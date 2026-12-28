import test from "node:test";
import assert from "node:assert/strict";
import {
  clearRememberedSyncEntity,
  lemonSyncEntityStorageKey,
  loadRememberedSyncEntity,
  resolveLemonSyncEntity,
  saveRememberedSyncEntity,
} from "../src/modules/treasury/lemonSyncEntity.ts";

function makeMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
    removeItem(key) {
      map.delete(key);
    },
  };
}

const E1 = { id: 1, name: "浙江柴本网络科技有限公司", is_active: true };
const E2 = { id: 2, name: "柴本咖啡有限公司", is_active: true };
const E3_INACTIVE = { id: 3, name: "已停用主体", is_active: false };

test("系统只有一个启用主体时自动选用，即使筛选为全部主体且存在已停用主体", () => {
  const res = resolveLemonSyncEntity({
    entities: [E1, E3_INACTIVE],
    currentEntityId: undefined,
    rememberedEntityId: undefined,
  });
  assert.equal(res.entityId, 1);
  assert.equal(res.source, "single_entity");
  assert.equal(res.needsSelection, false);
  assert.deepEqual(res.activeEntities, [E1]);
});

test("多主体时优先沿用当前页面已选的有效启用主体", () => {
  const res = resolveLemonSyncEntity({
    entities: [E1, E2],
    currentEntityId: 2,
    rememberedEntityId: 1,
  });
  assert.equal(res.entityId, 2);
  assert.equal(res.source, "current");
  assert.equal(res.needsSelection, false);
  assert.equal(res.staleRemembered, false);
});

test("多主体且当前筛选为全部主体时自动恢复上次记住的有效主体", () => {
  const res = resolveLemonSyncEntity({
    entities: [E1, E2],
    currentEntityId: undefined,
    rememberedEntityId: 2,
  });
  assert.equal(res.entityId, 2);
  assert.equal(res.source, "remembered");
  assert.equal(res.needsSelection, false);
  assert.equal(res.staleRemembered, false);
});

test("多主体且当前选了已停用主体时忽略停用主体并恢复有效记忆主体", () => {
  const res = resolveLemonSyncEntity({
    entities: [E1, E2, E3_INACTIVE],
    currentEntityId: 3,
    rememberedEntityId: 1,
  });
  assert.equal(res.entityId, 1);
  assert.equal(res.source, "remembered");
  assert.equal(res.needsSelection, false);
});

test("多主体且无当前有效选择也无有效记忆时标记需要弹窗引导选择，并识别失效记忆", () => {
  const fresh = resolveLemonSyncEntity({
    entities: [E1, E2],
    currentEntityId: undefined,
    rememberedEntityId: undefined,
  });
  assert.equal(fresh.entityId, undefined);
  assert.equal(fresh.source, "none");
  assert.equal(fresh.needsSelection, true);
  assert.equal(fresh.staleRemembered, false);

  const stale = resolveLemonSyncEntity({
    entities: [E1, E2, E3_INACTIVE],
    currentEntityId: undefined,
    rememberedEntityId: 3,
  });
  assert.equal(stale.entityId, undefined);
  assert.equal(stale.source, "none");
  assert.equal(stale.needsSelection, true);
  assert.equal(stale.staleRemembered, true);
});

test("无任何启用主体时无法确定有效主体并标记失效记忆", () => {
  const res = resolveLemonSyncEntity({
    entities: [E3_INACTIVE],
    currentEntityId: 3,
    rememberedEntityId: 1,
  });
  assert.equal(res.entityId, undefined);
  assert.equal(res.source, "none");
  assert.equal(res.needsSelection, true);
  assert.equal(res.staleRemembered, true);
  assert.deepEqual(res.activeEntities, []);
});

test("记住主体按用户隔离、校验非法值并兼容存储异常", () => {
  const storage = makeMemoryStorage();
  assert.equal(lemonSyncEntityStorageKey(7), "workos.lemon_sync.entity.v1:7");
  assert.equal(lemonSyncEntityStorageKey(undefined), "workos.lemon_sync.entity.v1:default");

  saveRememberedSyncEntity(storage, 7, 2);
  saveRememberedSyncEntity(storage, 8, 1);
  assert.equal(loadRememberedSyncEntity(storage, 7), 2);
  assert.equal(loadRememberedSyncEntity(storage, 8), 1);

  clearRememberedSyncEntity(storage, 7);
  assert.equal(loadRememberedSyncEntity(storage, 7), undefined);
  assert.equal(loadRememberedSyncEntity(storage, 8), 1);

  storage.setItem(lemonSyncEntityStorageKey(9), "not-a-number");
  assert.equal(loadRememberedSyncEntity(storage, 9), undefined);
  storage.setItem(lemonSyncEntityStorageKey(10), "0");
  assert.equal(loadRememberedSyncEntity(storage, 10), undefined);

  const brokenStorage = {
    getItem() {
      throw new Error("denied");
    },
    setItem() {
      throw new Error("quota");
    },
    removeItem() {
      throw new Error("denied");
    },
  };
  assert.doesNotThrow(() => saveRememberedSyncEntity(brokenStorage, 7, 2));
  assert.equal(loadRememberedSyncEntity(brokenStorage, 7), undefined);
  assert.doesNotThrow(() => clearRememberedSyncEntity(brokenStorage, 7));
});
