export type SyncEntityOption = {
  id: number;
  name: string;
  is_active: boolean;
};

export type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export type SyncEntityResolution = {
  entityId: number | undefined;
  source: "single_entity" | "current" | "remembered" | "none";
  needsSelection: boolean;
  staleRemembered: boolean;
  activeEntities: SyncEntityOption[];
};

const STORAGE_KEY_PREFIX = "workos.lemon_sync.entity.v1:";

export function lemonSyncEntityStorageKey(userId?: number): string {
  if (typeof userId === "number" && Number.isInteger(userId) && userId > 0) {
    return `${STORAGE_KEY_PREFIX}${userId}`;
  }
  return `${STORAGE_KEY_PREFIX}default`;
}

export function loadRememberedSyncEntity(
  storage: StorageLike | null | undefined,
  userId?: number,
): number | undefined {
  if (!storage) return undefined;
  try {
    const raw = storage.getItem(lemonSyncEntityStorageKey(userId));
    if (!raw) return undefined;
    const parsed = Number(raw);
    return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined;
  } catch {
    return undefined;
  }
}

export function saveRememberedSyncEntity(
  storage: StorageLike | null | undefined,
  userId: number | undefined,
  entityId: number,
): void {
  if (!storage || !Number.isInteger(entityId) || entityId <= 0) return;
  try {
    storage.setItem(lemonSyncEntityStorageKey(userId), String(entityId));
  } catch {
    // ignore storage errors (private mode / quota)
  }
}

export function clearRememberedSyncEntity(
  storage: StorageLike | null | undefined,
  userId?: number,
): void {
  if (!storage) return;
  try {
    storage.removeItem(lemonSyncEntityStorageKey(userId));
  } catch {
    // ignore storage errors
  }
}

export function resolveLemonSyncEntity({
  entities,
  currentEntityId,
  rememberedEntityId,
}: {
  entities: readonly SyncEntityOption[];
  currentEntityId?: number;
  rememberedEntityId?: number;
}): SyncEntityResolution {
  const activeEntities = entities.filter((item) => item.is_active);
  const activeIdSet = new Set(activeEntities.map((item) => item.id));
  const staleRemembered =
    rememberedEntityId !== undefined && !activeIdSet.has(rememberedEntityId);

  if (activeEntities.length === 1) {
    return {
      entityId: activeEntities[0].id,
      source: "single_entity",
      needsSelection: false,
      staleRemembered,
      activeEntities,
    };
  }

  if (activeEntities.length === 0) {
    return {
      entityId: undefined,
      source: "none",
      needsSelection: true,
      staleRemembered,
      activeEntities,
    };
  }

  if (currentEntityId !== undefined && activeIdSet.has(currentEntityId)) {
    return {
      entityId: currentEntityId,
      source: "current",
      needsSelection: false,
      staleRemembered,
      activeEntities,
    };
  }

  if (rememberedEntityId !== undefined && activeIdSet.has(rememberedEntityId)) {
    return {
      entityId: rememberedEntityId,
      source: "remembered",
      needsSelection: false,
      staleRemembered: false,
      activeEntities,
    };
  }

  return {
    entityId: undefined,
    source: "none",
    needsSelection: true,
    staleRemembered,
    activeEntities,
  };
}
