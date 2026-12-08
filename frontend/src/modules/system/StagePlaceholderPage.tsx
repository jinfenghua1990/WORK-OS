import { EmptyTrayIcon } from "@/shared/components/Icons";

interface StagePlaceholderPageProps {
  label: string;
  layer: string;
  stageCode: string;
  columns: string[];
}

export function StagePlaceholderPage({
  label,
  layer,
  stageCode,
  columns,
}: StagePlaceholderPageProps) {
  return (
    <>
      <div className="wb-page-header">
        <div className="wb-page-header-left">
          <span className="wb-page-title">{label}</span>
          <span className="wb-code-badge">
            {layer} · {stageCode}
          </span>
        </div>
        <span className="wb-code-badge">待接入</span>
      </div>

      <div className="wb-panel">
        <div className="wb-table-wrap">
          <table className="wb-table">
            <thead>
              <tr>
                {columns.map((col) => (
                  <th key={col}>{col}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <td colSpan={columns.length} className="wb-empty-cell">
                  <div className="wb-empty-box">
                    <EmptyTrayIcon />
                    <span>{`暂无记录 · ${stageCode}`}</span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
