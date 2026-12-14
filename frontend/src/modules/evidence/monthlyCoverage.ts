type PeriodFile = {
  file_category: string;
  period_ym?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  entity_id: number | null;
  storage_backend: string;
};

const DAY_MS = 86400000;

export function monthlyArchiveFiles<T extends PeriodFile>(files: T[], category: string, month: string, entityId?: number): T[] {
  if (entityId === undefined) return [];
  return files.filter(file => file.storage_backend === "r2" && file.entity_id === entityId &&
    file.period_ym === month && file.file_category.replace(/^import_/, "") === category);
}

export function coverageFor(files: PeriodFile[], category: string, month: string, entityId?: number) {
  const start = Date.parse(month + "-01T00:00:00Z");
  const next = new Date(start);
  next.setUTCMonth(next.getUTCMonth() + 1);
  const end = next.getTime();
  const totalDays = (end - start) / DAY_MS;
  const ranges = monthlyArchiveFiles(files, category, month, entityId)
    .filter(file => file.period_start && file.period_end)
    .map(file => ({
      start: Date.parse(file.period_start + "T00:00:00Z"),
      end: Date.parse(file.period_end + "T00:00:00Z") + DAY_MS,
    }))
    .filter(r => Number.isFinite(r.start) && Number.isFinite(r.end) && r.start >= start && r.end <= end && r.end > r.start)
    .sort((a, b) => a.start - b.start);
  let cursor = start;
  let coveredDays = 0;
  for (const range of ranges) {
    const from = Math.max(cursor, range.start);
    if (range.end <= from) continue;
    coveredDays += (range.end - from) / DAY_MS;
    cursor = range.end;
  }
  return {
    coveredDays,
    totalDays,
    complete: entityId !== undefined && totalDays > 0 && coveredDays === totalDays,
    rangeLabel: ranges.length ? new Date(ranges[0].start).toISOString().slice(0, 10) + " ～ " +
      new Date(Math.max(...ranges.map(r => r.end)) - DAY_MS).toISOString().slice(0, 10) : "—",
  };
}
