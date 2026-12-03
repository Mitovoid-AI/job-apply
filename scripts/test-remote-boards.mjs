// Checks lib/remote-boards.mjs on hand-written board items (no network): node scripts/test-remote-boards.mjs
// Each case: [normalizer, item, kept?, location shown when kept]
import { fromHimalayas, fromJobicy, fromRemoteOK, fromRemotive, fromWWRItem } from "./lib/remote-boards.mjs";
import { makeMatcher } from "./lib/match.mjs";

const NOW = Date.parse("2026-11-27T00:00:00Z");
const hm = (locationRestrictions, extra = {}) => ({ title: "AI Engineer", companyName: "Acme", locationRestrictions,
  applicationLink: "https://himalayas.app/companies/acme/jobs/ai-engineer", pubDate: "1795757893",
  description: "<p>Build LLM apps. 1+ years.</p>", ...extra });
const wwr = region => `<item><title>Acme: ML Engineer</title><region>${region}</region><link>https://weworkremotely.com/remote-jobs/acme-ml</link>` +
  `<pubDate>Wed, 26 Nov 2026 10:00:00 +0000</pubDate><description>&lt;p&gt;Hi&lt;/p&gt;</description></item>`;
const cases = [
  [fromHimalayas, hm(["India"]), true, "Remote (India)"],
  [fromHimalayas, hm([]), true, "Remote (worldwide)"],
  [fromHimalayas, hm(["United States"]), false],
  [fromHimalayas, hm(["Albania", "Austria", "Brazil", "India", "Japan", "Kenya"]), true, "Remote (most countries, incl. India)"],
  [fromHimalayas, hm(["India"], { expiryDate: String(NOW / 1000 - 3600) }), false],
  [fromRemoteOK, { position: "ML Engineer", company: "Acme", location: "US Only", url: "https://remoteOK.com/remote-jobs/1" }, false],
  [fromRemoteOK, { position: "ML Engineer", company: "Acme", location: "Worldwide", url: "https://remoteOK.com/remote-jobs/2" }, true, "Remote (Worldwide)"],
  [fromRemoteOK, { position: "ML Engineer", company: "Acme", location: "", url: "https://remoteOK.com/remote-jobs/3" }, true, "Remote (location not stated)"],
  [fromRemoteOK, { position: "ML Engineer", company: "Acme", location: "Indiana", url: "https://remoteOK.com/remote-jobs/4" }, false],
  [fromRemotive, { title: "AI Engineer", company_name: "Acme", candidate_required_location: "USA", url: "https://remotive.com/j/1" }, false],
  [fromRemotive, { title: "AI Engineer", company_name: "Acme", candidate_required_location: "LATAM, Europe, USA, Canada, APAC", url: "https://remotive.com/j/2" }, true, "Remote (LATAM, Europe, USA, Canada, APAC)"],
  [fromRemotive, { title: "AI Engineer", company_name: "Acme", candidate_required_location: "EMEA", url: "https://remotive.com/j/3" }, false],
  [fromWWRItem, wwr("Anywhere in the World"), true, "Remote (Anywhere in the World)"],
  [fromWWRItem, wwr("USA Only"), false],
  [fromJobicy, { jobTitle: "AI &amp; ML Engineer", companyName: "Acme", jobGeo: "APAC", url: "https://jobicy.com/jobs/1" }, true, "Remote (APAC)"],
];

let fail = 0;
for (const [fn, item, kept, where] of cases) {
  const j = fn(item, NOW);
  const ok = kept ? !!j && j.location === where && j.remote === true && /^https:\/\//.test(j.url) && j.source : j === null;
  if (!ok) { fail++; console.log(`FAIL ${fn.name}: expected ${kept ? where : "dropped"}, got ${j ? j.location : "dropped"}`); }
}
// Field mapping: the WWR title splits into company and title; the board's page is the job's url.
const w = fromWWRItem(wwr("Anywhere in the World"));
if (w.company !== "Acme" || w.title !== "ML Engineer" || w.url !== "https://weworkremotely.com/remote-jobs/acme-ml") { fail++; console.log("FAIL WWR fields", w); }
if (fromJobicy({ jobTitle: "AI &amp; ML Engineer", jobGeo: "APAC", url: "u" }).title !== "AI & ML Engineer") { fail++; console.log("FAIL Jobicy title unescape"); }
// The usual matcher still applies: remote jobs skip the location rule, not the role or seniority rules.
const { matches } = makeMatcher({ roles: ["AI Engineer", "ML Engineer"], expYears: 1, anywhere: false, aiProfile: true });
const asJob = title => fromHimalayas(hm(["India"], { title }), NOW);
for (const [title, shown] of [["AI Engineer", true], ["Senior AI Engineer", false], ["Account Executive", false]])
  if (matches(asJob(title)) !== shown) { fail++; console.log(`FAIL matcher: ${title} should be ${shown ? "shown" : "skipped"}`); }

console.log(fail ? `${fail} failed` : `all ${cases.length + 5} remote-board checks passed`);
process.exit(fail ? 1 : 0);
