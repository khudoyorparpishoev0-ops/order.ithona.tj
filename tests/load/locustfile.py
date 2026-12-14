"""Нагрузочные сценарии IT-HONA FINANCE (STAGE 3 §24). Только синтетика из seed_load.py, только тестовый стенд.

Каждый виртуальный пользователь занимает свою учётную запись (у TOTP своя защита от повтора кода),
входит по паролю и второму фактору и выполняет задачи своей роли:
  REQUESTER  — создаёт и отправляет заявку, загружает документ (PDF), смотрит свои заявки;
  CEO        — утверждает отправленные заявки своей компании (одновременное утверждение), смотрит сводку;
  CASHIER    — частично оплачивает утверждённые заявки из офисной кассы (одновременные оплаты);
  ACCOUNTANT — списки заявок, документы, отчёт.
Запуск: см. README.md. Пороги — ориентиры docs/SERVER_ACCEPTANCE_72H.md §5, не SLA.
"""
import itertools
import json
import os
import threading
import time
import uuid

import pyotp
from locust import HttpUser, between, events, task

API = "/api/v1"
DATA = json.load(open(os.environ["LOAD_ACCOUNTS"]))
_slots = itertools.cycle([(c, a) for c in DATA["companies"] for a in c["accounts"]])  # по компаниям: 5 = полный набор ролей
_lock = threading.Lock()
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class FinUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        with _lock:
            self.company, self.acc = next(_slots)
        self.role = self.acc["role"]
        self.client.get(f"{API}/auth/csrf", name="auth/csrf")
        self._post("/auth/login", {"email": self.acc["email"], "password": self.acc["password"]}, name="auth/login")
        code = pyotp.TOTP(self.acc["secret"]).now()
        self._post("/auth/2fa/verify", {"code": code}, name="auth/2fa/verify")

    def _headers(self, idem=False):
        h = {"X-CSRFToken": self.client.cookies.get("csrftoken", ""), "Referer": self.host}
        if idem:
            h["Idempotency-Key"] = f"load-{uuid.uuid4()}"
        return h

    def _post(self, path, body, name=None, idem=False):
        return self.client.post(API + path, json=body, headers=self._headers(idem), name=name or path)

    def _get(self, path, name=None):
        return self.client.get(API + path, headers=self._headers(), name=name or path)

    @task
    def work(self):
        getattr(self, f"as_{self.role.lower()}")()

    def as_requester(self):
        body = {"purpose": "Нагрузка: канцелярия", "expense_category_id": self.company["category"],
                "requested_amount": "50.00", "supplier_id": self.company["supplier"],
                "items": [{"name": "Бумага", "quantity": "1", "unit": "пачка", "price": "50.00"}]}
        r = self._post("/payment-requests", body, name="payment-requests [create]", idem=True)
        if r.status_code == 201:
            self._post(f"/payment-requests/{r.json()['id']}/submit", {}, name="payment-requests/{id}/submit",
                       idem=True)
        self.client.post(API + "/documents/files", files={"file": ("doc.pdf", PDF, "application/pdf")},
                         headers=self._headers(), name="documents/files [upload]")
        self._get("/payment-requests", name="payment-requests [list]")

    def _requests(self, status):
        r = self._get(f"/payment-requests?approval_status={status}", name=f"payment-requests [{status}]")
        return r.json().get("results", []) if r.status_code == 200 else []

    def as_ceo(self):
        for req in self._requests("SUBMITTED")[:3]:
            self._post(f"/payment-requests/{req['id']}/approve", {}, name="payment-requests/{id}/approve", idem=True)
        self._get("/treasury/summary", name="treasury/summary")
        self._get("/reports/cash-flow", name="reports [cash-flow]")

    def as_cashier(self):
        for req in self._requests("APPROVED")[:3]:
            # Повторная оплата той же суммы по той же заявке — штатный контроль 409 duplicate_suspected
            # (не дефект). Засчитывается успехом только этот код; любой другой отказ — ошибка.
            with self.client.post(API + f"/payment-requests/{req['id']}/payments",
                                  json={"source_money_account_id": self.company["office"], "amount": "20.00"},
                                  headers=self._headers(True), catch_response=True,
                                  name="payment-requests/{id}/payments [partial]") as r:
                if r.status_code == 409 and '"duplicate_suspected"' in r.text:
                    r.success()

    def as_accountant(self):
        self._get("/payment-requests", name="payment-requests [list]")
        reqs = self._requests("SUBMITTED")[:1]
        if reqs:  # список файлов требует owner_type/owner_id (иначе 422 по контракту)
            self._get(f"/documents/files?owner_type=payment_request&owner_id={reqs[0]['id']}",
                      name="documents/files [list by owner]")
        self._get("/reports/accountable", name="reports [accountable]")


@events.quitting.add_listener
def _report(environment, **_):
    stats = environment.stats.total
    environment.process_exit_code = 0
    print(f"LOAD_TOTAL requests={stats.num_requests} failures={stats.num_failures} "
          f"p95_ms={stats.get_response_time_percentile(0.95):.0f} at={time.strftime('%H:%M:%S')}")
