import test from "node:test";
import assert from "node:assert/strict";
import { overview, socialStatus, topFive } from "../frontend/control-center/src/socialOverview.ts";

const row = id => ({
  silver_job_id: id, actions: {original: "/open/original/example"},
  source_url: "https://jobs.example/" + id, product_readiness_status: "exact_match",
  research_state: {verification: "ORIGINAL_VERIFIED", disposition: "ORIGINAL_VERIFIED"},
  local_qualification: "met", profile_fit_decision: "preferred", affinity_preview_score: id,
});

test("count once per stored row, regardless of preferences or fallbacks", () => {
  const rows = [row(1), {...row(2), local_qualification:"missing"},
    {...row(3), actions:{ba:"fallback"}}, {...row(4), actions:{}},
    {...row(5), product_readiness_status:"excluded"},
    {...row(6), research_state:{obstacle:"VACANCY_EXPIRED"}}];
  assert.deepEqual(overview(rows), {original:2,open:2,excluded:2});
  assert.deepEqual(overview([]), {original:0,open:0,excluded:0});
  assert.deepEqual(topFive(rows,rows), [rows[0]]);
});

test("no promotion by score, title, portal or hidden duplicate", () => {
  const one = row(1);
  const duplicate = {...row(2),source_url:one.source_url};
  assert.deepEqual(topFive([one],[one,duplicate]), []);
  for (const changes of [{local_facts:{review:"not_relevant"}},{local_facts:{review:"unsure"}},
    {profile_fit_decision:"excluded"}, {affinity_preview_score:0}, {local_qualification:"open"},
    {actions:{portal:"verified"}}, {product_readiness_status:"review"}, {source_url:null},
    {research_state:{...one.research_state,obstacle:"ACCESS_RESTRICTED"}}]) {
    const rows = [{...one,...changes}];
    assert.deepEqual(topFive(rows,rows), []);
  }
  assert.equal(socialStatus({...one,actions:{portal:"verified"}}),"open");
});

test("bounded and stable without changing the stored order", () => {
  const rows = [1,3,2,5,4,6].map(row);
  assert.deepEqual(topFive(rows,rows).map(r=>r.silver_job_id),[6,5,4,3,2]);
  assert.equal(rows[0].silver_job_id,1);
});
