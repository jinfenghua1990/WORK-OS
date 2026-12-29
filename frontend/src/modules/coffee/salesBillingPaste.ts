const HEADERS = new Set([
  "订单号", "网店订单号", "平台订单号", "erp订单编号", "订单编号", "erp单号",
  "order_no", "platform_order_no", "orderno",
]);

function cleanToken(raw: string): string {
  return raw.replace(/^[\s"'“”]+|[\s"'“”]+$/g, "");
}

export function parsePastedOrderNumbers(raw: string): {
  numbers: string[];
  duplicateCount: number;
  skippedHeaders: number;
} {
  const numbers: string[] = [];
  const seen = new Set<string>();
  let duplicateCount = 0;
  let skippedHeaders = 0;
  for (const line of String(raw ?? "").split(/\r?\n/)) {
    if (!line.trim()) continue;
    let tokens: string[];
    if (line.includes("\t")) {
      const first = line.split("\t").map(cell => cell.trim()).find(Boolean);
      tokens = first ? [first] : [];
    } else {
      tokens = line.split(/[\s,，;；、]+/).filter(Boolean);
    }
    for (const token of tokens) {
      const value = cleanToken(token);
      if (!value) continue;
      if (HEADERS.has(value.toLowerCase())) {
        skippedHeaders += 1;
        continue;
      }
      if (seen.has(value)) {
        duplicateCount += 1;
        continue;
      }
      seen.add(value);
      numbers.push(value);
    }
  }
  return { numbers, duplicateCount, skippedHeaders };
}

export function mergeSelectedOrderIds(
  currentIds: number[],
  matchedIds: number[],
): { nextIds: number[]; addedCount: number; alreadySelectedCount: number } {
  const nextIds = [...currentIds];
  const original = new Set(currentIds);
  const seen = new Set(currentIds);
  let addedCount = 0;
  let alreadySelectedCount = 0;
  for (const id of matchedIds) {
    if (original.has(id)) {
      alreadySelectedCount += 1;
      continue;
    }
    if (seen.has(id)) continue;
    seen.add(id);
    nextIds.push(id);
    addedCount += 1;
  }
  return { nextIds, addedCount, alreadySelectedCount };
}
