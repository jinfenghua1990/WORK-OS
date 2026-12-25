const defaults: Record<string, string> = {
  "/yct/overview": "monthly",
  "/yct/invoices": "anomalies",
  "/yct/finance": "recon-ar",
  "/yct/tax": "tax-recon",
  "/yct/accounting": "journals",
  "/yct/connect": "lemon-finance",
};

export function sidebarTarget(path: string) {
  if (path.startsWith("/yct/")) return path;
  return path + (path.includes("?") ? "&" : "?") + "from=yct";
}

export function selectedPath(page: string, search: string) {
  const params = new URLSearchParams(search);
  const key = params.get("tab") || defaults[page];
  if (!key || !page.startsWith("/yct/")) {
    const section = params.get("section");
    return page + (section ? "?section=" + section : "");
  }
  if (page === "/yct/overview" && key === "coffee-profit") {
    const metric = params.get("metric");
    return page + "?tab=coffee-profit&metric=" + (metric === "purchase" || metric === "cost" ? metric : "profit");
  }
  if (page === "/yct/accounting" && key === "journals" && params.get("entry") === "create") {
    return page + "?tab=journals&entry=create";
  }
  const book = params.get("book");
  const detail = page === "/yct/accounting" && key === "books" && ["ledger","statements","cashflow","trial"].includes(book ?? "");
  const entry = params.get("entry");
  if (page === "/yct/accounting" && key === "books" && book === "balance" && (entry === "smart" || entry === "opening")) {
    return page + "?tab=books&book=balance&entry=" + entry;
  }
  return page + "?tab=" + key + (detail ? "&book=" + book : "");
}
