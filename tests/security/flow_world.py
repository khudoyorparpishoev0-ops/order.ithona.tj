"""Ленивый мир для матрицы прав новых модулей (заявки, подотчёт, документы, корректировки, периоды, поступления).

Объект создаётся при первом обращении по ключу — только то, что нужно конкретной строке матрицы.
Всё строится через API штатными ролями (tests/acceptance/flow.py); «заявка» мира создана БУХГАЛТЕРОМ:
по матрице её видят CEO, сам бухгалтер и кассир (после утверждения); инженеру и заявителю она не существует.
"""

import datetime as dt

OCT = dt.date(2026, 10, 1)


class FlowWorld(dict):
    def __init__(self, company, users, api_client_for):
        super().__init__()
        from acceptance.flow import Flow

        self.f = Flow(company, users, api_client_for, transfers=True)
        self.update(self.f.w)
        self["user_accountant"] = users["ACCOUNTANT"]

    def __missing__(self, key):
        if key.startswith("file_"):  # файл, загруженный самой ролью
            value = self.f.upload(key[5:])["id"]
        else:
            value = getattr(self, "_" + key)()
        self[key] = value
        return value

    # ---- заявки
    def _req_draft(self):
        return self.f.new_request("ACCOUNTANT", "300.00", submit=False)["id"]

    def _req_submitted(self):
        return self.f.new_request("ACCOUNTANT", "300.00")["id"]

    def _req_approved(self):
        return self.f.approved(who="ACCOUNTANT", amount="300.00")["id"]

    def _req_paid(self):
        rid = self.f.approved(who="ACCOUNTANT", amount="300.00")["id"]
        self.f.pay(rid, "300.00")
        return rid

    def _payment_id(self):
        return self.f.ok("CEO", "GET", f"/payment-requests/{self['req_paid']}/payments")["results"][0]["id"]

    def _req_doc(self):
        rid = self["req_paid"]
        doc = self.f.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
        self["doc"], self["file"] = doc["id"], doc["files"][0]["id"]
        return rid

    def _doc(self):
        self["req_doc"]
        return self["doc"]

    def _file(self):
        self["req_doc"]
        return self["file"]

    def _req_closed(self):
        rid = self["req_doc"]
        self.f.verify(rid, self["doc"])
        self.f.ok("CEO", "POST", f"/payment-requests/{rid}/close")
        return rid

    def _req_additional(self):
        """Утверждённая заявка с запросом дополнительного согласования от бухгалтера."""
        rid = self["req_approved"]
        self.f.ok("ACCOUNTANT", "POST", f"/payment-requests/{rid}/request-additional-approval",
                  {"new_amount": "350.00", "reason": "QA: подорожало"})  # fmt: skip
        return rid

    def _link_token(self):
        link = self.f.ok("ACCOUNTANT", "POST", f"/documents/files/{self['file']}/link")
        return link["url"].rstrip("/").rsplit("/", 1)[-1]

    # ---- подотчёт
    def _issue(self, send=True):
        body = {"payment_request_id": self["req_approved"], "from_account_id": str(self["office"].pk),
                "amount": "300.00"}  # fmt: skip
        return self.f.ok("CASHIER", "POST", "/accountable/issues", body)

    def _issue_sent(self):
        return self._issue()["id"]

    def _issue_received(self):
        iid = self["issue_sent"]
        self.f.ok("ACCOUNTANT", "POST", f"/accountable/issues/{iid}/confirm-receipt")
        return iid

    def _return_sent(self):
        self["issue_received"]
        row = self.f.ok("ACCOUNTANT", "POST", "/accountable/returns",
                        {"payment_request_id": self["req_approved"], "amount": "100.00"})  # fmt: skip
        return row["id"]

    # ---- корректировки, периоды
    def _adjustment(self):
        row = self.f.ok("CASHIER", "POST", "/adjustments", {
            "target_type": "transfer", "target_id": str(self["t_disc"].pk), "reason": "QA: разница осталась в кассе",
            "corrected_data": {"resolution": "RETURN"}})  # fmt: skip
        return row["id"]

    def _period_closed(self):
        row = self.f.ok("CEO", "POST", "/periods/close", {"type": "MONTH", "start": str(OCT)})
        return row["id"]

    def _recon_disc(self):
        row = self.f.ok("CASHIER", "POST", "/cash-reconciliations", {
            "money_account_id": str(self["office"].pk), "date": str(self["today"]), "actual_balance": "1.00"})
        return row["id"]

    def _acc_inactive(self):
        self.f.ok("CEO", "POST", f"/money-accounts/{self['adv'].pk}/deactivate")
        return str(self["adv"].pk)

    # ---- поступления
    def _contract_id(self):
        return str(self["contract"].pk)

    def _receipt(self):
        row = self.f.ok("CEO", "POST", "/customer-receipts", {
            "contract_id": self["contract_id"], "kind": "ADVANCE", "amount": "500.00",
            "money_account_id": str(self["onhand"].pk)})  # fmt: skip
        return row["id"]

    def _acceptance(self):
        row = self.f.ok("CEO", "POST", "/work-acceptances", {"contract_id": self["contract_id"], "amount": "200.00"})
        return row["id"]
