/**
 * scripts/lib/remote-boards.mjs — remote jobs open to people in India, from five free job-board APIs:
 * Himalayas, Jobicy, We Work Remotely, Remote OK and Remotive. Used by scan.mjs (Scan now).
 *
 * - Only jobs open to India are kept: the board lists India, Asia / APAC or worldwide. "US only",
 *   "Europe" and the like are dropped. Remote OK jobs with no location at all are kept and labelled.
 * - The role and seniority filter is scan.mjs's usual matcher, applied by the caller.
 * - Each job's url is its posting on the board it came from, and its source names the board: the
 *   boards' terms ask for a link back and a credit. Applying happens on that page.
 * - Remotive asks for at most 4 calls a day, so its answer is reused for 6 hours.
 */

const UA = "job-apply (personal job search; scans a few times a day)";
const TIMEOUT_MS = 25000;
const HIMALAYAS_PAGES = 8;       // 20 jobs a page, per target role
const HIMALAYAS_GAP_MS = 2500;   // searches go one at a time; no key, so the allowance is shared (1 s got HTTP 429)
const REMOTIVE_REUSE_MS = 6 * 3600e3;

// Worldwide or a region that includes India.
export const ELIGIBLE = /\b(worldwide|world|anywhere|global|globally|asia|apac|apj|south asia|india)\b/i;
export const BOARD_NAMES = { himalayas: "Himalayas", jobicy: "Jobicy", weworkremotely: "We Work Remotely",
  remoteok: "Remote OK", remotive: "Remotive" };

const strip = s => String(s || "").replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").replace(/\s+/g, " ").trim();
const unescape = s => String(s || "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
  .replace(/&#39;|&apos;/g, "'").replace(/&amp;/g, "&");
const iso = v => { const d = new Date(v); return isNaN(d) ? null : d.toISOString(); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function get(url, as = "json") {
  const r = await fetch(url, { headers: { "User-Agent": UA }, signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return as === "json" ? r.json() : r.text();
}

function job(source, { company, title, where, url, posted, department = "", description = "" }) {
  return { source, company: company || "", tier: "2", title: title || "", url: url || "",
    location: `Remote (${where})`, posted_at: posted, department, remote: true,
    snippet: strip(description).slice(0, 300), description: description || "" };
}

// ── Normalizers (one board item → a scan job, or null when it isn't open to India) ────────────
export function fromHimalayas(j, now = Date.now()) {
  const places = j.locationRestrictions || [];
  if (places.length && !places.some(p => /^india$/i.test(p))) return null;
  if (j.expiryDate && Number(j.expiryDate) * 1000 < now) return null;  // the terms ask to drop expired jobs
  const where = !places.length ? "worldwide" : places.length > 5 ? "most countries, incl. India" : places.join(", ");
  return job("himalayas", { company: j.companyName, title: j.title, where, url: j.applicationLink || j.guid,
    posted: j.pubDate ? iso(Number(j.pubDate) * 1000) : null, department: (j.categories || [])[0] || "",
    description: j.description || j.excerpt });
}
export function fromJobicy(j) {  // asked for with geo=india, so every job is open to India
  return job("jobicy", { company: j.companyName, title: unescape(j.jobTitle), where: strip(j.jobGeo) || "India",
    url: j.url, posted: iso(j.pubDate), department: (j.jobIndustry || [])[0] || "", description: j.jobDescription });
}
export function fromRemoteOK(j) {
  const loc = strip(j.location);
  if (loc && !ELIGIBLE.test(loc)) return null;
  return job("remoteok", { company: j.company, title: j.position, where: loc || "location not stated",
    url: j.url, posted: iso(j.date), department: (j.tags || [])[0] || "", description: j.description });
}
export function fromRemotive(j) {
  const loc = strip(j.candidate_required_location);
  if (!ELIGIBLE.test(loc)) return null;
  return job("remotive", { company: j.company_name, title: j.title, where: loc, url: j.url,
    posted: iso(j.publication_date), department: j.category || "", description: j.description });
}
export function fromWWRItem(xml) {  // one <item> of the We Work Remotely RSS feed
  const tag = t => unescape((xml.match(new RegExp(`<${t}>([\\s\\S]*?)</${t}>`)) || [])[1] || "").replace(/^<!\[CDATA\[|\]\]>$/g, "").trim();
  const region = tag("region");
  if (!ELIGIBLE.test(region)) return null;
  const full = tag("title");  // "Company: Title"
  const cut = full.indexOf(": ");
  return job("weworkremotely", { company: cut > 0 ? full.slice(0, cut) : "", title: cut > 0 ? full.slice(cut + 2) : full,
    where: region, url: tag("link") || tag("guid"), posted: iso(tag("pubDate")), department: tag("category"),
    description: tag("description") });
}

// ── Fetchers ──────────────────────────────────────────────────────────────────────────────────
async function himalayas(roles) {
  const out = [];
  let requests = 0;
  const search = async url => {
    requests++;
    try { return await get(url); }
    catch (e) {
      if (!/HTTP 429/.test(e.message)) throw e;
      await sleep(60000);  // too many requests: one more try a minute later
      return get(url);
    }
  };
  try {
    for (const role of roles) {
      for (let page = 1; page <= HIMALAYAS_PAGES; page++) {
        const d = await search(`https://himalayas.app/jobs/api/search?q=${encodeURIComponent(role)}&country=India&page=${page}`);
        out.push(...(d.jobs || []).map(j => fromHimalayas(j)).filter(Boolean));
        await sleep(HIMALAYAS_GAP_MS);
        if ((d.jobs || []).length < 20 || page * 20 >= (d.totalCount || 0)) break;
      }
    }
  } catch (e) {
    if (!out.length) throw e;
    out.partial = `stopped after ${requests} searches: ${e.message}`;  // keep what came back
  }
  return out;
}
async function jobicy() {
  const d = await get("https://jobicy.com/api/v2/remote-jobs?count=50&geo=india");
  return (d.jobs || []).map(fromJobicy);
}
async function remoteok() {
  const d = await get("https://remoteok.com/api");
  return d.slice(1).map(fromRemoteOK).filter(Boolean);  // the first item is their terms notice
}
async function weworkremotely() {
  const x = await get("https://weworkremotely.com/remote-jobs.rss", "text");
  return (x.match(/<item>[\s\S]*?<\/item>/g) || []).map(fromWWRItem).filter(Boolean);
}
async function remotive(saved) {
  let raw = saved?.remotive_cache;
  if (!raw || Date.now() - Date.parse(raw.at) > REMOTIVE_REUSE_MS)
    raw = { at: new Date().toISOString(), jobs: (await get("https://remotive.com/api/remote-jobs")).jobs || [] };
  return { jobs: raw.jobs.map(fromRemotive).filter(Boolean), cache: raw };
}

/** Every board, each on its own (one failing doesn't stop the others).
 *  Returns { jobs, descriptions: {url: html}, boards: {name: {jobs} | {error}}, remotive_cache }. */
export async function scanRemoteBoards(roles, saved = null) {
  const boards = {}, jobs = [];
  let remotiveCache = saved?.remotive_cache || null;
  const run = async (name, fn) => {
    try {
      let got = await fn();
      if (name === "remotive") { remotiveCache = got.cache; got = got.jobs; }
      const fresh = got.filter(j => j.url && j.title);
      jobs.push(...fresh);
      boards[name] = got.partial ? { jobs: fresh.length, error: got.partial } : { jobs: fresh.length };
    } catch (e) { boards[name] = { error: e.message }; }
  };
  await Promise.all([
    run("himalayas", () => himalayas(roles)),
    run("jobicy", jobicy), run("remoteok", remoteok), run("weworkremotely", weworkremotely),
    run("remotive", () => remotive(saved)),
  ]);
  const seen = new Set(), unique = [], descriptions = {};
  for (const j of jobs) {
    if (seen.has(j.url)) continue;
    seen.add(j.url);
    descriptions[j.url] = j.description;
    delete j.description;
    unique.push(j);
  }
  return { jobs: unique, descriptions, boards, remotive_cache: remotiveCache };
}
