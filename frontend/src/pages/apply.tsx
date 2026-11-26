import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { AlertTriangle, Check, Copy, ExternalLink, FileText, Loader2, MonitorUp, Send, ShieldCheck, Square } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { AppShell } from '@/components/app-shell'
import { CompanyAvatar, FitBadge, GradeBadge } from '@/components/badges'
import { useTasks } from '@/components/tasks'
import { api, patch, pdfUrl, post } from '@/lib/api'
import type {
  AutoApplyItem, AutoApplyRun, AutoApplyState, Batch, BatchField, BatchJob, BatchSummary, WindowState,
} from '@/lib/types'
import { cn } from '@/lib/utils'

const SOURCE_STYLE: Record<BatchField['source'], string> = {
  profile: 'text-muted-foreground',
  resume: 'text-muted-foreground',
  edited: 'text-sky-700 dark:text-sky-400',
  draft: 'text-violet-700 dark:text-violet-400',
  need: 'text-amber-700 dark:text-amber-400',
  empty: 'text-muted-foreground',
}
const SOURCE_LABEL: Record<BatchField['source'], string> = {
  profile: 'from profile', resume: 'tailored resume', edited: 'edited by you',
  draft: 'draft', need: 'needs you', empty: 'left empty',
}

function FieldRow({ field, onSave }: { field: BatchField; onSave: (edit: Partial<BatchField>) => void }) {
  const [value, setValue] = useState(field.value ?? '')
  useEffect(() => setValue(field.value ?? ''), [field.value])
  const needs = field.required && (!value || field.source === 'need')
  const id = `f-${field.key}`
  const commit = (v: string) => v !== (field.value ?? '') && onSave({ value: v })

  let control: React.ReactNode
  if (field.type === 'file') {
    control = <p className="truncate pt-1.5 text-sm text-muted-foreground">{value || '—'}</p>
  } else if (field.type === 'select' && field.options?.length) {
    control = (
      <Select value={value || undefined} onValueChange={v => { setValue(v); commit(v) }}>
        <SelectTrigger id={id} className={cn('w-full', needs && 'border-amber-500')}>
          <SelectValue placeholder="Choose an answer" />
        </SelectTrigger>
        <SelectContent>
          {field.options.map(o => <SelectItem key={o} value={o}>{o}</SelectItem>)}
        </SelectContent>
      </Select>
    )
  } else if (field.type === 'textarea' || field.source === 'draft') {
    control = (
      <Textarea id={id} value={value} rows={3} onChange={e => setValue(e.target.value)} onBlur={e => commit(e.target.value)}
        className={cn(needs && 'border-amber-500')} />
    )
  } else {
    control = (
      <Input id={id} value={value} onChange={e => setValue(e.target.value)} onBlur={e => commit(e.target.value)}
        className={cn(needs && 'border-amber-500')} placeholder={field.required ? 'Required' : 'Optional'} />
    )
  }

  return (
    <div className="grid gap-1.5 py-2.5 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] sm:gap-4">
      <div className="space-y-0.5">
        <Label htmlFor={id} className="leading-snug">
          {field.label}
          {field.required && <span className="text-amber-600"> *</span>}
        </Label>
        <p className={cn('text-xs', SOURCE_STYLE[needs ? 'need' : field.source])}>
          {needs ? SOURCE_LABEL.need : SOURCE_LABEL[field.source]}
          {field.note ? ` · ${field.note}` : ''}
        </p>
      </div>
      <div className="space-y-1.5">
        {control}
        {field.source === 'draft' && (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <Switch checked={!!field.approved} onCheckedChange={v => onSave({ approved: v })} />
            {field.approved ? 'Approved: this text may be submitted' : 'Approve this draft'}
          </label>
        )}
      </div>
    </div>
  )
}

function WindowBanner() {
  const qc = useQueryClient()
  const { isRunning } = useTasks()
  const open = isRunning('window')
  const confirm = useMutation({
    mutationFn: (w: WindowState) => api(`/apply/batches/${w.batch}/jobs/${w.n}/submitted`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries()
      toast.success('Marked as applied')
    },
    onError: e => toast.error((e as Error).message),
  })
  const { data } = useQuery({
    queryKey: ['window'],
    queryFn: () => api<WindowState>('/apply/window'),
    refetchInterval: open ? 2000 : false,
  })
  if (!data || data.status === 'idle') return null
  const who = `${data.company} · ${data.role}`
  const text: Record<WindowState['status'], string> = {
    idle: '',
    opening: `Opening ${who} in a Chrome window…`,
    filling: `Filling the form for ${who}…`,
    waiting: `Your turn: check the Chrome window for ${who} and press Submit there.`,
    submitting: `Submitting ${who}: Submit was pressed, waiting for the confirmation page…`,
    needs_you: `${who}: not submitted yet. ${data.reason ?? ''} The Chrome window is waiting for you.`,
    submitted: `${who}: submitted. It's marked Applied in your pipeline.`,
    closed: `${who}: the window was closed. Nothing was submitted.`,
    timeout: `${who}: the window timed out. Nothing was submitted.`,
  }
  const left = [...(data.missing ?? []), ...(data.problems ?? []).map(p => p.label)]
  return (
    <div className={cn('rounded-md border p-3 text-sm',
      data.status === 'submitted' ? 'border-emerald-500/40 bg-emerald-500/10'
        : data.status === 'needs_you' ? 'border-amber-500/40 bg-amber-500/10' : 'border-sky-500/30 bg-sky-500/10')}>
      <div className="flex items-center gap-2">
        {['opening', 'filling', 'submitting'].includes(data.status) && <Loader2 className="size-4 animate-spin" />}
        {data.status === 'needs_you' && <AlertTriangle className="size-4 shrink-0 text-amber-600" />}
        {data.status === 'submitted' && <Check className="size-4 text-emerald-600" />}
        <span>{text[data.status]}</span>
      </div>
      {(data.status === 'waiting' || data.status === 'needs_you') && left.length > 0 && (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
          Fill these in the window yourself: {[...new Set(left)].join(' · ')}
        </p>
      )}
      {(data.status === 'closed' || data.status === 'timeout') && (
        <div className="mt-2 flex items-center gap-2 text-xs">
          <span>Did you press Submit before closing it?</span>
          <Button size="sm" variant="outline" onClick={() => confirm.mutate(data)} disabled={confirm.isPending}>
            Yes, mark as applied
          </Button>
        </div>
      )}
    </div>
  )
}

// Submit from the dashboard: one job per click, after a confirmation. The window fills the form and
// presses the site's Submit only if nothing's empty and no CAPTCHA shows; otherwise it waits for you.
function SubmitButton({ batch, job, blockedReason }: { batch: string; job: BatchJob; blockedReason: string | null }) {
  const { start, isRunning } = useTasks()
  const [open, setOpen] = useState(false)
  const busy = isRunning('window')
  return (
    <>
      <Button variant="default" disabled={!!blockedReason || busy} onClick={() => setOpen(true)}
        title={blockedReason ? `Not ready: ${blockedReason}` : 'Fill the form and press its Submit button for you'}>
        <Send /> Submit
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Submit your application to {job.company}?</DialogTitle>
            <DialogDescription>
              {job.role}. A Chrome window opens on this laptop, fills every answer shown on this page, attaches
              {job.resume_pdf ? ' your tailored resume' : ' your resume'} and presses the site's Submit button. If a
              required field is empty, a CAPTCHA shows up or the site reports an error, it stops and leaves the window
              for you. This can't be undone once the site accepts it.
            </DialogDescription>
          </DialogHeader>
          {!!job.consent?.length && (
            <p className="flex items-start gap-2 rounded-md border p-2 text-xs text-muted-foreground">
              <ShieldCheck className="mt-0.5 size-4 shrink-0" />
              <span>By submitting you agree to: {job.consent.join(' · ')}</span>
            </p>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button onClick={() => {
              setOpen(false)
              start(`/apply/batches/${batch}/jobs/${job.n}/submit`, `Submitting to ${job.company}`)
            }}>
              <Send /> Submit application
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function JobBlock({ batch, job }: { batch: string; job: BatchJob }) {
  const qc = useQueryClient()
  const { start, isRunning } = useTasks()
  const opening = isRunning('window', `${batch}:${job.n}`)
  const save = useMutation({
    mutationFn: (body: { fields?: Partial<BatchField>[]; ready?: boolean }) =>
      patch<Batch>(`/apply/batches/${batch}/jobs/${job.n}`, { fields: body.fields ?? [], ready: body.ready ?? null }),
    onSuccess: b => {
      qc.setQueryData(['batch', batch], b)
      qc.invalidateQueries({ queryKey: ['batches'] })
    },
    onError: e => toast.error((e as Error).message),
  })
  const blockedReason = job.summary.needs
    ? `${job.summary.needs} required answer${job.summary.needs === 1 ? '' : 's'} missing`
    : job.summary.drafts_pending
      ? `${job.summary.drafts_pending} draft${job.summary.drafts_pending === 1 ? '' : 's'} not approved`
      : null
  const done = job.result?.status

  return (
    <Card className={cn(job.ready && !done && 'ring-1 ring-emerald-500/40')}>
      <CardHeader className="flex flex-row flex-wrap items-center gap-3 space-y-0">
        <Badge variant="outline" className="tabular-nums">#{job.n}</Badge>
        <CompanyAvatar name={job.company} />
        <div className="min-w-0 flex-1">
          <CardTitle className="truncate text-base">{job.role}</CardTitle>
          <p className="truncate text-sm text-muted-foreground">{job.company}</p>
        </div>
        {job.fit && <FitBadge fit={job.fit} />}
        <GradeBadge grade={job.grade} />
        {job.resume_pdf && (
          <Button variant="ghost" size="sm" asChild>
            <a href={pdfUrl(job.resume_pdf)} target="_blank" rel="noreferrer"><FileText /> Resume</a>
          </Button>
        )}
        <Button variant="ghost" size="sm" asChild>
          <a href={job.url} target="_blank" rel="noreferrer">Form <ExternalLink /></a>
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {done ? (
          <p className="flex items-center gap-2 rounded-md bg-muted p-2 text-sm">
            <Check className="size-4 text-emerald-600" /> {done} {job.result?.at ? `on ${job.result.at.slice(0, 10)}` : ''}
            {job.result?.note ? ` · ${job.result.note}` : ''}
          </p>
        ) : null}
        {!!job.blockers?.length && (
          <div className="flex items-start gap-2 rounded-md bg-amber-500/10 p-2 text-sm text-amber-800 dark:text-amber-300">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{job.blockers.join(' · ')}</span>
          </div>
        )}
        <div className="divide-y">
          {job.fields.map(f => (
            <FieldRow key={f.key} field={f} onSave={edit => save.mutate({ fields: [{ key: f.key, ...edit }] })} />
          ))}
        </div>
        {!!job.consent?.length && (
          <div className="flex items-start gap-2 rounded-md border p-2 text-xs text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-4 shrink-0" />
            <span>By submitting you agree to: {job.consent.join(' · ')}</span>
          </div>
        )}
        {!done && (
          <div className="flex flex-wrap items-center gap-3 border-t pt-3">
            <SubmitButton batch={batch} job={job} blockedReason={blockedReason} />
            <Button variant="outline" onClick={() => !opening && start(`/apply/batches/${batch}/jobs/${job.n}/open`, `Form for ${job.company}`)}>
              {opening ? <Loader2 className="animate-spin" /> : <MonitorUp />}
              {opening ? 'Form window open…' : 'Open filled form'}
            </Button>
            <span className="text-xs text-muted-foreground">
              Submit fills the form and presses its Submit button for you. Open filled form fills it and lets you
              press Submit yourself.{job.summary.needs ? ` ${job.summary.needs} answer${job.summary.needs === 1 ? '' : 's'} left for you to fill in.` : ''}
            </span>
          </div>
        )}
        {!done && (
          <div className="flex flex-wrap items-center gap-3">
            <Switch id={`ready-${job.n}`} checked={job.ready}
              onCheckedChange={v => {
                if (v && blockedReason) toast.warning(`Not ready yet: ${blockedReason}`)
                else save.mutate({ ready: v })
              }} />
            <Label htmlFor={`ready-${job.n}`} className="text-xs font-normal text-muted-foreground">
              Or mark ready for Claude Code to submit
            </Label>
            {blockedReason && <span className="text-xs text-amber-700 dark:text-amber-400">{blockedReason}</span>}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

// ── Automatic apply (jobs ticked on the Jobs page, submitted in a hidden browser) ──
const RUN_LABEL: Record<AutoApplyState, string> = {
  queued: 'Waiting', preparing: 'Preparing', ready: 'Ready to submit', filling: 'Filling the form',
  submitting: 'Submitting', code_needed: 'Email code needed', applied: 'Applied', needs_you: 'Needs you',
  unconfirmed: 'Unconfirmed', failed: 'Failed', skipped: 'Skipped', stopped: 'Stopped', interrupted: 'Interrupted',
}
const RUN_TONE: Partial<Record<AutoApplyState, string>> = {
  applied: 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400',
  code_needed: 'bg-sky-500/15 text-sky-700 dark:text-sky-400',
  needs_you: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
  unconfirmed: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
  failed: 'bg-rose-500/12 text-rose-700 dark:text-rose-400',
}
const WORKING: AutoApplyState[] = ['queued', 'preparing', 'ready', 'filling', 'submitting']
const RUN_ORDER: AutoApplyState[] = ['code_needed', 'needs_you', 'submitting', 'filling', 'ready', 'preparing', 'queued',
  'unconfirmed', 'failed', 'applied', 'skipped', 'stopped', 'interrupted']
const CAN_OPEN: AutoApplyState[] = ['needs_you', 'failed', 'stopped', 'interrupted']

function CodeBox({ item }: { item: AutoApplyItem }) {
  const qc = useQueryClient()
  const [code, setCode] = useState('')
  const send = useMutation({
    mutationFn: () => post<AutoApplyRun>('/autoapply/code', { job_id: item.job_id, code }),
    onSuccess: run => {
      qc.setQueryData(['autoapply'], run)
      setCode('')
    },
    onError: e => toast.error((e as Error).message),
  })
  return (
    <form className="flex flex-wrap items-center gap-2" onSubmit={e => { e.preventDefault(); if (code.trim()) send.mutate() }}>
      <Input value={code} onChange={e => setCode(e.target.value)} placeholder="Code from the email" autoComplete="off"
        aria-label={`Email code for ${item.company}`} className="h-8 w-44 font-mono" />
      <Button size="sm" type="submit" disabled={!code.trim() || send.isPending}><Send /> Send code</Button>
      <span className="text-xs text-muted-foreground">
        Sent to {item.code_hint ?? 'your email'}{item.code_expires ? ` · the form waits until ${item.code_expires.slice(11, 16)}` : ''}
      </span>
    </form>
  )
}

function AutoApplyPanel({ onOpenBatch }: { onOpenBatch: (batch: string) => void }) {
  const qc = useQueryClient()
  const { start, isRunning } = useTasks()
  const { data: run } = useQuery({
    queryKey: ['autoapply'],
    queryFn: () => api<AutoApplyRun>('/autoapply'),
    refetchInterval: q => (['running', 'stopping'].includes(q.state.data?.status ?? '') ? 2000 : false),
  })
  const stop = useMutation({
    mutationFn: () => post<AutoApplyRun>('/autoapply/stop'),
    onSuccess: r => qc.setQueryData(['autoapply'], r),
    onError: e => toast.error((e as Error).message),
  })
  const last = useRef(run?.status)
  useEffect(() => {  // a finished run changes batches, the tracker and job statuses
    if (last.current && last.current !== run?.status && run?.status === 'done') qc.invalidateQueries()
    last.current = run?.status
  }, [run?.status, qc])
  if (!run || !run.jobs?.length) return null

  const c = run.counts ?? {}
  const total = run.jobs.length
  const working = WORKING.reduce((n, s) => n + (c[s] ?? 0), 0)
  const status = {
    running: `Applying in a hidden browser: ${c.applied ?? 0} of ${total} applied so far.`,
    stopping: 'Stopping: the job in progress finishes, forms waiting for a code keep waiting.',
    done: `Finished${run.finished_at ? ` at ${run.finished_at.slice(11, 16)}` : ''}: ${c.applied ?? 0} of ${total} applied.`,
    interrupted: 'The dashboard stopped during this run. Tick the jobs again to retry them.',
    idle: '',
  }[run.status]
  const rows = [...run.jobs].sort((a, b) => RUN_ORDER.indexOf(a.state) - RUN_ORDER.indexOf(b.state))

  return (
    <Card className="mb-4">
      <CardHeader className="flex flex-row flex-wrap items-center gap-3 space-y-0">
        <div className="min-w-0 flex-1">
          <CardTitle className="text-base">Automatic apply</CardTitle>
          <p className="text-sm text-muted-foreground">{status}</p>
        </div>
        {run.status === 'running' && (
          <Button size="sm" variant="outline" onClick={() => stop.mutate()} disabled={stop.isPending}>
            <Square /> Stop
          </Button>
        )}
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="flex flex-wrap gap-1.5">
          {!!c.code_needed && <Badge variant="secondary" className={RUN_TONE.code_needed}>{c.code_needed} need an email code</Badge>}
          {!!c.needs_you && <Badge variant="secondary" className={RUN_TONE.needs_you}>{c.needs_you} need you</Badge>}
          {!!working && <Badge variant="secondary">{working} in progress</Badge>}
          {!!c.applied && <Badge variant="secondary" className={RUN_TONE.applied}>{c.applied} applied</Badge>}
          {!!c.unconfirmed && <Badge variant="secondary" className={RUN_TONE.unconfirmed}>{c.unconfirmed} unconfirmed</Badge>}
          {!!c.failed && <Badge variant="secondary" className={RUN_TONE.failed}>{c.failed} failed</Badge>}
          {!!c.skipped && <Badge variant="secondary">{c.skipped} skipped</Badge>}
        </div>
        <div className="divide-y">
          {rows.map(it => (
            <div key={it.job_id} className="space-y-1.5 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <CompanyAvatar name={it.company} />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">{it.title}</div>
                  <div className="truncate text-xs text-muted-foreground">{it.company}</div>
                </div>
                <Badge variant="secondary" className={cn('font-normal', RUN_TONE[it.state])}>
                  {WORKING.includes(it.state) && <Loader2 className="animate-spin" />}
                  {RUN_LABEL[it.state]}
                </Badge>
              </div>
              {it.state === 'applied' && it.proof
                ? <p className="pl-10 text-xs text-emerald-700 dark:text-emerald-400">Confirmed by the site: “{it.proof}”</p>
                : it.reason && <p className="pl-10 text-xs text-muted-foreground">{it.reason}</p>}
              {it.state === 'code_needed' && <div className="pl-10"><CodeBox item={it} /></div>}
              {CAN_OPEN.includes(it.state) && it.batch && it.n != null && (
                <div className="flex flex-wrap gap-2 pl-10">
                  <Button size="sm" variant="outline" disabled={isRunning('window')}
                    onClick={() => start(`/apply/batches/${it.batch}/jobs/${it.n}/open`, `Form for ${it.company}`)}>
                    <MonitorUp /> Open filled form
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => onOpenBatch(it.batch!)}>Edit answers</Button>
                </div>
              )}
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}

export default function ApplyPage() {
  const [params, setParams] = useSearchParams()
  const { data: batches = [], isLoading } = useQuery({ queryKey: ['batches'], queryFn: () => api<BatchSummary[]>('/apply/batches') })
  const name = params.get('batch') ?? batches[0]?.name
  const { data: batch } = useQuery({
    queryKey: ['batch', name],
    queryFn: () => api<Batch>(`/apply/batches/${name}`),
    enabled: !!name,
  })

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success('Copied. Paste it into Claude Code.')
    } catch {
      toast.error("Couldn't copy. Select the text and copy it yourself.")
    }
  }

  return (
    <AppShell title="Apply">
      <AutoApplyPanel onOpenBatch={b => setParams({ batch: b })} />
      {!isLoading && batches.length === 0 ? (
        <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
          <Send className="size-8 text-muted-foreground" />
          <h2 className="text-base font-medium">No applications prepared yet</h2>
          <p className="text-sm text-muted-foreground">
            After each scan, jobs at your level are prepared here automatically: tailored resume, every form answer, and
            a grade. You can also open any job and press Prepare application.
          </p>
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <div className="space-y-2">
            {batches.map(b => (
              <button key={b.name} onClick={() => setParams({ batch: b.name })}
                className={cn('w-full rounded-lg border p-3 text-left text-sm hover:bg-muted',
                  b.name === name && 'border-primary bg-muted')}>
                <div className="font-medium">{b.name}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {b.jobs} job{b.jobs === 1 ? '' : 's'} · {b.ready} ready · {b.submitted} sent
                </div>
                {(b.needs > 0 || b.drafts_pending > 0) && (
                  <div className="mt-1 text-xs text-amber-700 dark:text-amber-400">
                    {b.needs ? `${b.needs} answers needed` : ''}
                    {b.needs && b.drafts_pending ? ' · ' : ''}
                    {b.drafts_pending ? `${b.drafts_pending} drafts to approve` : ''}
                  </div>
                )}
              </button>
            ))}
          </div>

          {batch && (
            <div className="space-y-4">
              {batch.changed_since_shown && (
                <p className="rounded-md border border-sky-500/30 bg-sky-500/10 p-2 text-sm">
                  You changed this batch after Claude showed it to you. When you send the command, Claude lists your
                  changes and asks once before submitting.
                </p>
              )}
              <WindowBanner />
              {batch.jobs.map(j => <JobBlock key={j.n} batch={batch.name} job={j} />)}

              <div className="sticky bottom-0 -mx-4 border-t bg-background/95 px-4 py-3 backdrop-blur md:-mx-6 md:px-6">
                {batch.submit_command ? (
                  <div className="flex flex-wrap items-center gap-3">
                    <code className="rounded-md bg-muted px-2 py-1 text-sm">{batch.submit_command}</code>
                    <Button size="sm" onClick={() => copy(batch.submit_command!)}><Copy /> Copy command</Button>
                    <span className="text-xs text-muted-foreground">
                      Paste it into Claude Code. Nothing is submitted from this page.
                    </span>
                  </div>
                ) : (
                  <span className="text-sm text-muted-foreground">
                    Mark jobs as ready to get the command for Claude Code.
                  </span>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </AppShell>
  )
}
