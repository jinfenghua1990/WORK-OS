import { useEffect, useState } from "react";
import { Alert } from "antd";
import { apiFetch } from "../../shared/api/client";
import DataCleanupPanel from "./DataCleanupPanel";

type Entity = { id: number; code: string; name: string; is_active: boolean };

export default function DataRebuildPage({ isOwner }: { isOwner: boolean }) {
  const [entities, setEntities] = useState<Entity[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOwner) return;
    let active = true;
    void apiFetch<Entity[]>("/api/v1/foundation/entities")
      .then(rows => {
        if (active) setEntities(rows.filter(row => row.is_active));
      })
      .catch((e: Error) => {
        if (active) setError(e.message);
      });
    return () => { active = false; };
  }, [isOwner]);

  if (!isOwner) return <Alert type="warning" showIcon message="仅系统所有者有权执行数据清理与重建" />;

  return (
    <>
      {error && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={error} />}
      <DataCleanupPanel entities={entities} />
    </>
  );
}
