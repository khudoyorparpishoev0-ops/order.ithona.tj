import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test("колокольчик и экран уведомлений: свои события, отметка прочитанным, счётчик; события директора другим ролям не существуют", async ({ browser }) => {
  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  const bell = ceo.getByTestId("bell");
  await expect(bell).toHaveAttribute("data-unread", /^[12]$/);
  const before = Number(await bell.getAttribute("data-unread"));
  await bell.click();
  await expect(ceo.getByTestId("notifications-screen")).toBeVisible();
  await expect(ceo.getByTestId("notif-REQUEST_SUBMITTED")).toContainText("Заявка № 7 ждёт утверждения");
  await expect(ceo.getByTestId("notif-SECURITY_ACCESS_DENIED")).toContainText("Попытка доступа к закрытому разделу");
  await expect(ceo.getByTestId("notif-REQUEST_SUBMITTED").getByTestId("notif-open")).toHaveAttribute("href", /\/requests\/0000/);
  // Текст уведомления не содержит сумм: только событие и номер.
  await expect(ceo.getByTestId("notif-list")).not.toContainText(/TJS|USD|сомони/);
  const unreadRow = ceo.locator('[data-testid="notif-SECURITY_ACCESS_DENIED"][data-read="0"]');
  if (await unreadRow.count()) {
    await unreadRow.getByTestId("notif-read").click();
    await expect(ceo.getByTestId("notif-SECURITY_ACCESS_DENIED")).toHaveAttribute("data-read", "1");
    await expect(bell).toHaveAttribute("data-unread", String(before - 1));
  }
  await ceo.getByTestId("notif-read-all").click();
  await expect(bell).toHaveAttribute("data-unread", "0");
  await expect(ceo.getByTestId("bell-count")).toHaveCount(0);
  await ceo.getByLabel("Показать").selectOption("1");
  await expect(ceo.getByTestId("notif-empty")).toBeVisible();

  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  await requester.goto("/notifications");
  await expect(requester.getByTestId("notif-REQUEST_RETURNED")).toContainText("Заявка № 5 возвращена на доработку");
  await expect(requester.getByTestId("notif-SECURITY_ACCESS_DENIED")).toHaveCount(0);
  await expect(requester.getByTestId("notif-REQUEST_SUBMITTED")).toHaveCount(0);
  // Тексты событий директора не попадают в страницу другой роли даже в словаре.
  const html = await requester.content();
  expect(html).not.toContain("Попытка доступа к закрытому разделу");
  expect(html).not.toContain("ждёт утверждения");
  const foreign = await requester.request.post("/api/v1/notifications/n-1/read", { headers: { "Idempotency-Key": "x" } });
  expect([403, 404]).toContain(foreign.status());
});
