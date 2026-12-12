import type { ReactNode } from "react";
import { AdjustmentCard, AdjustmentsScreen, FinanceSettingsScreen, PeriodsScreen, FxRatesScreen } from "./control/ControlScreens";
import { AuditScreen, BackupsScreen, CurrenciesScreen, PayablesScreen } from "./control/AdminScreens";
import { AccountsTurnoverScreen, JournalEntryCard, JournalScreen } from "./control/LedgerScreens";
import { ReportsCatalogue, ReportView } from "./reports/ReportScreens";
import { HistoryReconciliationScreen, OpeningSourceScreen, RevaluationScreen } from "./control/HistoryScreens";
import { CompanySettingsScreen, DocumentRequirementsScreen, ExpenseCategoriesScreen, RequestPrint, SecurityEventsScreen, SettingsIndexScreen } from "./control/RefScreens";
import { CounterpartyCard, ReceiptCard, UserCard } from "./cards/DetailCards";
import { CounterpartyScreen } from "./CounterpartyScreen";
import { BudgetsControl, ProjectBudget, ProjectCard, ProjectContract, ProjectNew, ProjectsList } from "./ProjectScreens";
import { NotificationsScreen } from "./NotificationsScreen";
import { UsersScreen } from "./UsersScreen";
import { AccountableScreen, EmployeeAccountableScreen, IssueScreen, MyAccountableScreen } from "./requests/AccountableScreens";
import { AccountantDashboard, CashierDashboard, CeoDashboard, OwnRequestsDashboard } from "./requests/DashboardScreens";
import { ReceiptsScreen, ReceivablesScreen } from "./requests/ReceivableScreens";
import { ApprovalsScreen, RequestCard, RequestEdit, RequestNew, RequestsList, VerificationScreen } from "./requests/RequestScreens";
import { FxScreen, ReconciliationHistoryScreen, ReconciliationScreen } from "./money/CashOpsScreens";
import { AccountCard, AccountDirectoryScreen, AccountsScreen, InTransitScreen, OpeningBalancesScreen, ReservationsScreen } from "./money/MoneyScreens";
import { TransferCard, TransfersScreen } from "./money/TransferScreens";

// Виды счетов и ключи заголовков разделов директора перечислены только здесь, в серверном модуле: в общий клиентский
// JS-бандл они не попадают, а в страницу попадают лишь у роли, которой эта страница доступна.
const CEO_KINDS = ["CEO_ON_HAND", "HOME_CASH"] as const;
const CREATABLE_KINDS = ["OFFICE_CASH", "BANK", ...CEO_KINDS] as const;

/**
 * Страницы, у которых уже есть рабочий экран на настоящем API. Остальные страницы карты — заглушки модуля.
 * Сюда попадают только после серверной проверки роли (resolvePage): экран не рендерится для роли без доступа.
 */
export const SCREENS: Record<string, (id: string) => ReactNode> = {
  "P-010": () => <CeoDashboard />,
  "P-011": () => <CashierDashboard />,
  "P-012": () => <AccountantDashboard />,
  "P-013": () => <OwnRequestsDashboard titleKey="dash.engineerTitle" />,
  "P-014": () => <OwnRequestsDashboard />,
  "P-020": () => <AccountsScreen titleKey="moneyCeo.title" summary />,
  "P-021": () => <AccountsScreen titleKey="moneyCeo.kind.CEO_ON_HAND" kinds={["CEO_ON_HAND"]} />,
  "P-022": () => <AccountsScreen titleKey="moneyCeo.kind.HOME_CASH" kinds={["HOME_CASH"]} />,
  "P-023": () => <AccountsScreen titleKey="money.kind.OFFICE_CASH" kinds={["OFFICE_CASH"]} />,
  "P-024": () => <AccountsScreen titleKey="money.bankTitle" kinds={["BANK"]} />,
  "P-025": (id) => <AccountCard id={id} />,
  "P-026": () => <InTransitScreen />,
  "P-027": () => <TransfersScreen />,
  "P-028": (id) => <TransferCard id={id} />,
  "P-029": () => <ReconciliationScreen />,
  "P-030": () => <ReconciliationHistoryScreen />,
  "P-031": () => <FxScreen />,
  "P-032": () => <FxRatesScreen />,
  "P-033": () => <RevaluationScreen />,
  "P-034": () => <ReservationsScreen />,
  "P-035": () => <AccountDirectoryScreen kinds={CREATABLE_KINDS} />,
  "P-036": () => <OpeningBalancesScreen />,
  "P-040": () => <RequestsList />,
  "P-041": () => <RequestNew />,
  "P-042": (id) => <RequestEdit id={id} />,
  "P-043": (id) => <RequestCard id={id} />,
  "P-044": () => <ApprovalsScreen />,
  "P-045": (id) => <RequestPrint id={id} />,
  "P-049": () => <VerificationScreen />,
  "P-050": () => <DocumentRequirementsScreen />,
  "P-055": () => <AccountableScreen />,
  "P-056": () => <MyAccountableScreen />,
  "P-057": (id) => <EmployeeAccountableScreen id={id} />,
  "P-058": () => <AdjustmentsScreen />,
  "P-059": (id) => <AdjustmentCard id={id} />,
  "P-060": () => <IssueScreen />,
  "P-065": () => <ProjectsList />,
  "P-066": (id) => <ProjectCard id={id} />,
  "P-067": (id) => <ProjectContract id={id} />,
  "P-068": (id) => <ProjectBudget id={id} />,
  "P-069": () => <BudgetsControl />,
  "P-070": () => <ProjectNew />,
  "P-075": () => <CounterpartyScreen kind="customers" />,
  "P-076": (id) => <CounterpartyCard kind="customers" id={id} />,
  "P-077": () => <ReceiptsScreen />,
  "P-078": (id) => <ReceiptCard id={id} />,
  "P-079": () => <ReceivablesScreen />,
  "P-085": () => <CounterpartyScreen kind="suppliers" />,
  "P-086": (id) => <CounterpartyCard kind="suppliers" id={id} />,
  "P-089": () => <PayablesScreen />,
  "P-110": () => <ExpenseCategoriesScreen />,
  "P-130": () => <ReportsCatalogue />,
  "P-131": (id) => <ReportView code={id} />,
  "P-134": () => <ReportView code="expense-recognition" />,
  "P-140": () => <PeriodsScreen />,
  "P-143": () => <JournalScreen />,
  "P-144": (id) => <JournalEntryCard id={id} />,
  "P-145": () => <AccountsTurnoverScreen />,
  "P-163": () => <HistoryReconciliationScreen />,
  "P-164": () => <OpeningSourceScreen />,
  "P-180": () => <SettingsIndexScreen />,
  "P-181": () => <CompanySettingsScreen />,
  "P-182": () => <FinanceSettingsScreen />,
  "P-183": () => <UsersScreen />,
  "P-184": (id) => <UserCard id={id} />,
  "P-185": () => <CurrenciesScreen />,
  "P-186": () => <AuditScreen />,
  "P-187": () => <SecurityEventsScreen />,
  "P-188": () => <BackupsScreen />,
  "P-900": () => <NotificationsScreen />,
};
