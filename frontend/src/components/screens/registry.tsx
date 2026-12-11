import type { ReactNode } from "react";
import { CounterpartyScreen } from "./CounterpartyScreen";
import { BudgetsControl, ProjectBudget, ProjectCard, ProjectContract, ProjectNew, ProjectsList } from "./ProjectScreens";
import { UsersScreen } from "./UsersScreen";

/**
 * Страницы, у которых уже есть рабочий экран на настоящем API. Остальные страницы карты — заглушки модуля.
 * Сюда попадают только после серверной проверки роли (resolvePage): экран не рендерится для роли без доступа.
 */
export const SCREENS: Record<string, (id: string) => ReactNode> = {
  "P-065": () => <ProjectsList />,
  "P-066": (id) => <ProjectCard id={id} />,
  "P-067": (id) => <ProjectContract id={id} />,
  "P-068": (id) => <ProjectBudget id={id} />,
  "P-069": () => <BudgetsControl />,
  "P-070": () => <ProjectNew />,
  "P-075": () => <CounterpartyScreen kind="customers" />,
  "P-085": () => <CounterpartyScreen kind="suppliers" />,
  "P-183": () => <UsersScreen />,
};
