// Checks the matching rules in lib/match.mjs: node scripts/test-match.mjs
// Each case: [profile, title, shown?, label when shown ("core" = your role, "adjacent"), location]
import { makeMatcher, baseTitle, listingKey, dedupeListings, normUrl } from "./lib/match.mjs";
const AI = makeMatcher({ roles: ["AI Engineer", "ML Engineer", "Machine Learning Engineer", "Applied Scientist"], expYears: 1, anywhere: false, aiProfile: true });
const BE = makeMatcher({ roles: ["Backend Developer", "Frontend Developer", "Product Manager"], expYears: 1, anywhere: false, aiProfile: false });
const job = (title, location = "Bangalore") => ({ title, location, snippet: "", remote: false });
const cases = [
  [BE, "Backend Developer", true, "core"], [BE, "Frontend Developer - React", true, "core"],
  [BE, "Product Manager, Payments", true, "core"], [BE, "Developer, Backend (Node.js)", true, "core"],
  [BE, "Machine Learning Engineer", false], [BE, "Data Scientist", false], [BE, "Sales Executive", false],
  [BE, "Senior Backend Developer", false], [BE, "Senior Product Manager", false], [BE, "Senior Backend Software Engineer", false],
  [AI, "Machine Learning Engineer II", true, "core"], [AI, "Engineer, Machine Learning", true, "core"],
  [AI, "Research Engineer, Machine Learning (RL Velocity)", true, "core"], [AI, "AI/ML Engineer", true, "core"],
  [AI, "Applied Scientist III", true, "core"], [AI, "Data Scientist", true, "adjacent"],
  [AI, "Network Operations Engineer, AI Networking", true, "adjacent"], [AI, "Staff Engineer 1 – Salesforce AI", false],
  [AI, "Backend Developer", false], [AI, "Senior Backend Software Engineer", false],
  [AI, "Research Scientist, Discovery (Engineering & Applied Sciences)", false],
  [AI, "ML Engineer", false, null, "Indianapolis, IN"], [AI, "ML Engineer", true, "core", "Remote - India"],
  [AI, "ML Engineer", true, "core", "Gurugram"],
];
let bad = 0;
for (const [m, t, shown, label, loc] of cases) {
  const got = m.matches(job(t, loc)), role = m.roleMatch(job(t, loc));
  const ok = got === shown && (!shown || role === label);
  if (!ok) bad++;
  console.log(ok ? "ok  " : "FAIL", t, loc || "", "->", got ? role : "hidden");
}

// Duplicate listings: [title, title after dropping a trailing place]
for (const [t, want] of [
  ["Software Engineer, AI Data - Aarhus, Denmark", "Software Engineer, AI Data"],
  ["Software Engineer, AI Data - Albuquerque, NM, USA", "Software Engineer, AI Data"],
  ["Software Engineer, AI Data - Winston-Salem, NC, USA", "Software Engineer, AI Data"],
  ["Software Engineer, AI Data - Belfast, United Kingdom", "Software Engineer, AI Data"],
  ["Software Engineer, AI Data - Košice, Slovakia", "Software Engineer, AI Data"],
  ["AI Engineer - Bangalore (Hybrid)", "AI Engineer"], ["ML Engineer (Remote - US)", "ML Engineer"],
  ["Data Labeling Associate - Spanish", "Data Labeling Associate - Spanish"],
  ["Engineer - AI/ML", "Engineer - AI/ML"], ["AI-Automation Engineer Intern", "AI-Automation Engineer Intern"],
  ["Machine Learning Engineer II, Responsible AI", "Machine Learning Engineer II, Responsible AI"],
]) {
  const ok = baseTitle(t) === want;
  if (!ok) bad++;
  console.log(ok ? "ok  " : "FAIL", "base title:", t, "->", baseTitle(t));
}
const same = (a, b) => listingKey({ company: "X", title: a }) === listingKey({ company: "X", title: b });
for (const [a, b, want] of [
  ["🌎 AI Trainer (ML Engineering), Remote- Contract", "AI Trainer (ML Engineering) | Remote - Contract", true],
  ["AI Automation Engineer Intern", "AI-Automation Engineer Intern", true],
  ["Data Labeling Associate - Spanish", "Data Labeling Associate - Tamil", false],
]) {
  const ok = same(a, b) === want;
  if (!ok) bad++;
  console.log(ok ? "ok  " : "FAIL", "same listing:", a, "/", b, "->", same(a, b));
}
// Kept from a group: the tracked copy, else the India one; the count of postings goes with it.
const posts = ["Aarhus, Denmark", "Ahmedabad, India", "Austin, TX, USA"].map((c, i) =>
  ({ company: "Speechify", title: `Software Engineer, AI Data - ${c}`, location: "Remote", url: `https://x.io/j/${i}/`, remote: true }));
const keptIndia = dedupeListings(posts), keptTracked = dedupeListings(posts, new Set([normUrl("https://x.io/j/2")]));
const okKeep = keptIndia.length === 1 && keptIndia[0].url.includes("/j/1/") && keptIndia[0].copies === 3 && keptTracked[0].url.includes("/j/2/");
if (!okKeep) bad++;
console.log(okKeep ? "ok  " : "FAIL", "dedupe keeps the India copy, or the tracked one");
console.log(bad ? `${bad} FAILED` : "all passed");
process.exit(bad ? 1 : 0);
