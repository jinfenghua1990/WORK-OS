import { useLayoutEffect, useRef, useState } from "react";
import { useTabActive } from "../components/TabActivity";

/**
 * 锁定整个列表页在当前视口内：
 * - 顶部页头、筛选栏、表头固定不动
 * - 仅表格内容区（ant-table-body）内部滚动
 * - 底部分页栏固定保留在页面底部
 */
export function useLockedTableHeight(bottomGap = 18) {
  const tabActive = useTabActive();
  const wrapRef = useRef<HTMLDivElement>(null);
  const tableWrapRef = useRef<HTMLDivElement>(null);
  const [modH, setModH] = useState(640);
  const [tableBodyH, setTableBodyH] = useState(400);

  useLayoutEffect(() => {
    if (!tabActive) return;
    const calcMod = () => {
      const top = wrapRef.current?.getBoundingClientRect().top ?? 90;
      setModH(Math.max(420, Math.floor(window.innerHeight - top - bottomGap)));
    };
    calcMod();
    window.addEventListener("resize", calcMod);
    return () => window.removeEventListener("resize", calcMod);
  }, [bottomGap, tabActive]);

  useLayoutEffect(() => {
    if (!tabActive) return;
    const el = tableWrapRef.current;
    if (!el) return;
    const measure = () => {
      const total = el.clientHeight;
      if (total <= 0) return;
      const thead = el.querySelector(".ant-table-thead") as HTMLElement | null;
      const pag = el.querySelector(".ant-table-pagination") as HTMLElement | null;
      const theadH = thead?.offsetHeight || 36;
      const pagH = pag ? pag.offsetHeight + 12 : 44;
      setTableBodyH(Math.max(140, Math.floor(total - theadH - pagH - 4)));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [modH, tabActive]);

  return { wrapRef, tableWrapRef, modH, tableBodyH };
}
