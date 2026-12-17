export type WarehouseProfile = {
  countryCode: string; province: string; city: string; address: string; zipCode: string;
  businessTypes: string[]; inventoryStrategy: string; priority: number;
  contactName: string; contactPhone: string; note: string;
};

const prefix = "ALSVID-WH-V1:";
export const emptyWarehouseProfile = (): WarehouseProfile => ({
  countryCode: "CN", province: "", city: "", address: "", zipCode: "",
  businessTypes: ["B2B"], inventoryStrategy: "SHARED", priority: 100,
  contactName: "", contactPhone: "", note: "",
});
export function readWarehouseProfile(note: string): WarehouseProfile {
  if (note.startsWith(prefix)) {
    try { return { ...emptyWarehouseProfile(), ...JSON.parse(note.slice(prefix.length)) }; }
    catch { /* Preserve malformed or historical notes as plain text. */ }
  }
  return { ...emptyWarehouseProfile(), businessTypes: [], note };
}
export function writeWarehouseProfile(profile: WarehouseProfile): string {
  return prefix + JSON.stringify(profile);
}
