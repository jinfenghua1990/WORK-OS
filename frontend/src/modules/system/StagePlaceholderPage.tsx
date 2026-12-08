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
      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <span className="wb-page-title">{label}</span>
          <span className="wb-code-meta">
            {layer} · {stageCode}
          </span>
        </div>
        <span className="wb-code-meta">待接入</span>
      </div>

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
            <tr className="wb-empty-row">
              <td colSpan={columns.length}>{`暂无数据 · ${stageCode}`}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </>
  );
}
