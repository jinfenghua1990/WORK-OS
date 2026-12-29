export type ResolvableLine = {
  itemName: string;
  taxClassificationCode: string;
  taxClassificationShortName: string;
  taxRateType: number;
  resolveMessages?: string[];
};

export type TaxResolveTarget = {
  idx: number;
  itemName: string;
  spec: string;
  unit: string;
  taxRateType: number;
};

export type TaxResolveResultItem = {
  index: number;
  tax_classification_code: string;
  tax_classification_short_name: string;
  tax_rate_type: number | null;
  messages: string[];
  ok: boolean;
};

export function isResolvableLine(line: ResolvableLine): boolean {
  return line.itemName.trim() !== "";
}

export function isLineMissingTaxClassification(line: ResolvableLine): boolean {
  return !line.taxClassificationCode.trim() || !line.taxClassificationShortName.trim();
}

export function collectTaxResolveTargets<T extends ResolvableLine & { spec: string; unit: string }>(
  lines: T[],
  onlyMissing: boolean,
): TaxResolveTarget[] {
  const targets: TaxResolveTarget[] = [];
  lines.forEach((line, idx) => {
    if (!isResolvableLine(line)) return;
    if (onlyMissing && !isLineMissingTaxClassification(line)) return;
    targets.push({
      idx,
      itemName: line.itemName.trim(),
      spec: line.spec.trim(),
      unit: line.unit.trim(),
      taxRateType: line.taxRateType,
    });
  });
  return targets;
}

export function applyTaxResolveResults<T extends ResolvableLine>(
  lines: T[],
  targets: TaxResolveTarget[],
  items: TaxResolveResultItem[],
): T[] {
  return lines.map((line, idx) => {
    const targetPos = targets.findIndex((t) => t.idx === idx);
    if (targetPos === -1) return line;
    const hit = items.find((x) => x.index === targetPos);
    if (!hit) return line;
    return {
      ...line,
      taxClassificationCode: hit.tax_classification_code,
      taxClassificationShortName: hit.tax_classification_short_name,
      taxRateType: hit.tax_rate_type ?? line.taxRateType,
      resolveMessages: hit.messages,
    };
  });
}

export function listLinesMissingTaxFields<T extends ResolvableLine>(lines: T[]): T[] {
  return lines.filter((line) => isResolvableLine(line) && isLineMissingTaxClassification(line));
}
