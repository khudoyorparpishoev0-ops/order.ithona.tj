import { getTranslations } from "next-intl/server";
import { Skeleton } from "@/components/ui/States";

export default async function Loading() {
  const t = await getTranslations("states");
  return <Skeleton lines={5} label={t("loading")} />;
}
