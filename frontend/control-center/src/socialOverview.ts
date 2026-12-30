// Read only the server snapshot. A link or preference alone never verifies a vacancy.
type Row = {
  silver_job_id: number;
  actions?: Record<string,string>;
  source_url?: string | null;
  product_readiness_status?: string;
  research_state?: { verification?: string; obstacle?: string; disposition: string };
  local_qualification?: string;
  local_facts?: Record<string,string>;
  profile_fit_decision?: string;
  affinity_preview_score?: number | null;
};

export function socialStatus(row: Row) {
  const state = row.research_state;
  if (row.product_readiness_status === "excluded" || state?.obstacle === "VACANCY_EXPIRED" ||
      state?.disposition === "VACANCY_EXPIRED") return "excluded";
  if (row.actions?.original && row.source_url && row.product_readiness_status === "exact_match" &&
      state?.verification === "ORIGINAL_VERIFIED" && state.disposition === "ORIGINAL_VERIFIED" &&
      !state.obstacle) return "original";
  return "open";
}

export function overview(rows: Row[]) {
  const counts = { original: 0, open: 0, excluded: 0 };
  for (const row of rows) counts[socialStatus(row)]++;
  return counts;
}

export function topFive<T extends Row>(visible: T[], all: Row[]): T[] {
  // A filter must never turn a duplicate into an unambiguous recommendation.
  const occurrences = new Map<string,number>();
  for (const row of all) {
    if (row.source_url) occurrences.set(row.source_url, (occurrences.get(row.source_url) ?? 0) + 1);
  }
  return visible.filter(row => socialStatus(row) === "original" &&
      occurrences.get(row.source_url!) === 1 && row.local_qualification === "met" &&
      row.local_facts?.review !== "not_relevant" && row.local_facts?.review !== "unsure" &&
      row.profile_fit_decision === "preferred" && (row.affinity_preview_score ?? 0) > 0)
    .sort((a,b) => b.affinity_preview_score! - a.affinity_preview_score! || a.silver_job_id - b.silver_job_id)
    .slice(0,5);
}
