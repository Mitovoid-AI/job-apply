import { Badge } from '@/components/ui/badge'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { FIT_LABEL, STATUS_LABEL, initials, yearsText } from '@/lib/format'
import type { AiGrade, Fit, MatchScore, Status } from '@/lib/types'
import { cn } from '@/lib/utils'

const FIT_STYLE = {
  fits: 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400',
  stretch: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
  senior: 'bg-rose-500/12 text-rose-700 dark:text-rose-400',
  unknown: 'bg-muted text-muted-foreground',
} as const

export function FitBadge({ fit }: { fit: Fit | null }) {
  if (!fit) return <span className="text-xs text-muted-foreground">—</span>
  const years = yearsText(fit.min, fit.max)
  const badge = (
    <Badge variant="secondary" className={cn('font-normal', FIT_STYLE[fit.level])}>
      {years ? `${years} · ` : ''}
      {FIT_LABEL[fit.level]}
    </Badge>
  )
  if (!fit.quote) return badge
  return (
    <Tooltip>
      <TooltipTrigger asChild>{badge}</TooltipTrigger>
      <TooltipContent className="max-w-xs">“…{fit.quote}…”</TooltipContent>
    </Tooltip>
  )
}

const GRADE_STYLE: Record<string, string> = {
  A: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400',
  B: 'bg-teal-500/15 text-teal-700 dark:text-teal-400',
  C: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
  D: 'bg-orange-500/15 text-orange-700 dark:text-orange-400',
  F: 'bg-rose-500/15 text-rose-700 dark:text-rose-400',
}

export function GradeBadge({ grade, score }: { grade?: string | null; score?: number | null }) {
  if (!grade) return <span className="text-xs text-muted-foreground">—</span>
  return (
    <Badge variant="secondary" className={cn('font-medium tabular-nums', GRADE_STYLE[grade] ?? '')}>
      {grade}
      {score != null ? ` · ${Number(score).toFixed(1)}` : ''}
    </Badge>
  )
}

// Quick match score (every job) plus the AI grade letter once a job has one.
export function MatchBadge({ match, ai }: { match?: MatchScore | null; ai?: AiGrade | null }) {
  if (!match && !ai) return <span className="text-xs text-muted-foreground">—</span>
  const s = match?.score ?? 0
  const tone = s >= 80 ? GRADE_STYLE.A : s >= 65 ? GRADE_STYLE.B : s >= 50 ? GRADE_STYLE.C : GRADE_STYLE.F
  const badge = (
    <span className="inline-flex items-center gap-1">
      {match && <Badge variant="secondary" className={cn('font-medium tabular-nums', tone)}>{match.score}</Badge>}
      {ai && <Badge variant="outline" className={cn('font-medium', GRADE_STYLE[ai.grade] ?? '')}>AI {ai.grade}</Badge>}
    </span>
  )
  return (
    <Tooltip>
      <TooltipTrigger asChild>{badge}</TooltipTrigger>
      <TooltipContent className="max-w-xs space-y-1 text-left">
        {ai && <p>AI {ai.grade}{ai.score != null ? ` (${ai.score})` : ''}: {ai.summary}</p>}
        {!!match?.skills.length && <p>Shared skills: {match.skills.join(', ')}</p>}
        {!!(ai?.gaps.length || match?.gaps.length) && <p>Gaps: {(ai?.gaps.length ? ai.gaps : match!.gaps).join(', ')}</p>}
        {!ai && <p className="opacity-70">Quick score from your CV. Open the job for an AI grade.</p>}
      </TooltipContent>
    </Tooltip>
  )
}

export function StatusBadge({ status }: { status?: Status | null }) {
  if (!status) return <span className="text-xs text-muted-foreground">New</span>
  const muted = ['rejected', 'withdrawn', 'expired'].includes(status)
  return (
    <Badge variant="outline" className={cn('font-normal', muted && 'text-muted-foreground')}>
      {STATUS_LABEL[status]}
    </Badge>
  )
}

function hue(name: string) {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360
  return h
}

export function CompanyAvatar({ name, className }: { name: string; className?: string }) {
  return (
    <div
      aria-hidden
      className={cn('flex size-8 shrink-0 items-center justify-center rounded-md text-xs font-medium', className)}
      style={{ backgroundColor: `hsl(${hue(name)} 70% 50% / 0.14)`, color: `hsl(${hue(name)} 60% 38%)` }}
    >
      {initials(name)}
    </div>
  )
}
