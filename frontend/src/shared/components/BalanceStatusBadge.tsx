import { CheckCircleFilled, ExclamationCircleFilled } from "@ant-design/icons";
import type { ReactNode } from "react";

export interface BalanceStatusBadgeProps {
  /** Whether balance / difference equals zero (green) or non-zero (red). */
  isZero: boolean;
  label: ReactNode;
  size?: "large" | "compact";
  title?: string;
}

export function BalanceStatusBadge({
  isZero,
  label,
  size = "large",
  title,
}: BalanceStatusBadgeProps) {
  return (
    <span
      className={`wos-balance-badge is-${size} ${isZero ? "is-zero" : "is-nonzero"}`}
      title={title}
      data-balance-state={isZero ? "zero" : "nonzero"}
    >
      {isZero ? <CheckCircleFilled /> : <ExclamationCircleFilled />}
      <span>{label}</span>
    </span>
  );
}
