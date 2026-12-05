"use client";

import { ModelMapView } from "@/components/ModelMap";
import { Empty, Loader, PageHeader } from "@/components/ui";
import { endpoints } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useLoad } from "@/lib/session";

export default function ModelPage() {
  const { t } = useI18n();
  const loaded = useLoad(endpoints.modelMap, "model-map");
  return (
    <>
      <PageHeader title={t("model.title")} lead={t("model.lead")} />
      <p className="-mt-3 mb-5 max-w-3xl text-sm text-slate-500 dark:text-slate-400">{t("model.legend")}</p>
      <Loader loaded={loaded}>
        {(map) => (map.models.length === 0 ? <Empty>{t("model.empty")}</Empty> : <ModelMapView map={map} />)}
      </Loader>
    </>
  );
}
