import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Check, ChevronDown, ChevronRight, Clapperboard, Copy, Hash, Pencil, Plus, Share2, ThumbsDown, ThumbsUp } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

export interface PlatformScoreItem {
  platform: string;
  score: number;
  verdict?: string | null;
  strengths?: string[] | null;
  weaknesses?: string[] | null;
  best_format?: string | null;
  suggested_caption?: string | null;
  hashtags?: string[] | null;
}

function scoreColor(score: number): string {
  if (score >= 75) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 50) return "text-amber-600 dark:text-amber-400";
  return "text-red-600 dark:text-red-400";
}

function scoreBarColor(score: number): string {
  if (score >= 75) return "bg-emerald-500";
  if (score >= 50) return "bg-amber-500";
  return "bg-red-500";
}

export function SocialPlatformCard({
  item,
  label,
  Icon,
  color,
  platformClipCount,
  onSelectForPlatform,
}: {
  item: PlatformScoreItem;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
  color: string;
  platformClipCount: number;
  onSelectForPlatform: () => void;
}) {
  const { toast } = useToast();
  const [showDetails, setShowDetails] = useState(false);
  const [editingCaption, setEditingCaption] = useState(false);
  const [captionDraft, setCaptionDraft] = useState(item.suggested_caption ?? "");
  const [copiedCaption, setCopiedCaption] = useState(false);
  const [copiedTags, setCopiedTags] = useState(false);

  const score = Math.round(item.score);
  const hasDetails = (item.strengths?.length ?? 0) > 0 || (item.weaknesses?.length ?? 0) > 0;

  const copyText = async (text: string, which: "caption" | "tags") => {
    try {
      await navigator.clipboard.writeText(text);
      if (which === "caption") {
        setCopiedCaption(true);
        setTimeout(() => setCopiedCaption(false), 1500);
      } else {
        setCopiedTags(true);
        setTimeout(() => setCopiedTags(false), 1500);
      }
      toast({ description: which === "caption" ? "Caption copied." : "Hashtags copied." });
    } catch {
      toast({ variant: "destructive", description: "Clipboard copy failed." });
    }
  };

  return (
    <TooltipProvider delayDuration={150}>
      <div className="border border-border rounded-lg p-4 space-y-3 bg-card/40 flex flex-col">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <Icon className={`h-5 w-5 ${color}`} />
            <span className="font-medium">{label}</span>
          </div>
          <Tooltip>
            <TooltipTrigger asChild>
              <div className="text-right cursor-help">
                <div className={`text-2xl font-bold font-mono leading-none ${scoreColor(score)}`}>{score}</div>
                <div className="text-[10px] text-muted-foreground mt-0.5">Predicted platform fit (0–100)</div>
              </div>
            </TooltipTrigger>
            <TooltipContent side="left" className="max-w-[220px] text-xs">
              Predicted platform fit (0–100) based on hook strength, pacing, and audience match for {label}.
            </TooltipContent>
          </Tooltip>
        </div>

        <div className="h-1.5 bg-muted rounded-full overflow-hidden">
          <div className={`h-full ${scoreBarColor(score)}`} style={{ width: `${score}%` }} />
        </div>

        {item.verdict && <p className="text-sm text-muted-foreground">{item.verdict}</p>}

        {hasDetails && (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setShowDetails((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
            >
              {showDetails ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              {showDetails ? "Hide details" : "Show details"}
            </button>
            {showDetails && (
              <div className="space-y-2 pt-1">
                {item.strengths && item.strengths.length > 0 && (
                  <div className="space-y-1">
                    {item.strengths.map((str, i) => (
                      <div key={i} className="flex gap-2 text-xs text-muted-foreground">
                        <ThumbsUp className="h-3.5 w-3.5 text-emerald-500 shrink-0 mt-0.5" />
                        <span>{str}</span>
                      </div>
                    ))}
                  </div>
                )}
                {item.weaknesses && item.weaknesses.length > 0 && (
                  <div className="space-y-1">
                    {item.weaknesses.map((str, i) => (
                      <div key={i} className="flex gap-2 text-xs text-muted-foreground">
                        <ThumbsDown className="h-3.5 w-3.5 text-red-500 shrink-0 mt-0.5" />
                        <span>{str}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {item.best_format && (
          <div className="flex gap-2 text-xs text-muted-foreground">
            <Clapperboard className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            <span>{item.best_format}</span>
          </div>
        )}

        {(captionDraft || item.suggested_caption) && (
          <div className="bg-muted/50 rounded p-2.5 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">Suggested caption</span>
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-[11px] gap-1"
                  onClick={() => copyText(captionDraft || item.suggested_caption || "", "caption")}
                >
                  {copiedCaption ? <Check className="h-3 w-3 text-emerald-500" /> : <Copy className="h-3 w-3" />}
                  Copy
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-[11px] gap-1"
                  onClick={() => setEditingCaption((v) => !v)}
                >
                  <Pencil className="h-3 w-3" />
                  {editingCaption ? "Done" : "Edit"}
                </Button>
              </div>
            </div>
            {editingCaption ? (
              <Textarea
                value={captionDraft}
                onChange={(e) => setCaptionDraft(e.target.value)}
                rows={3}
                className="text-xs bg-background"
              />
            ) : (
              <p className="text-xs leading-relaxed whitespace-pre-wrap">{captionDraft || item.suggested_caption}</p>
            )}
          </div>
        )}

        {item.hashtags && item.hashtags.length > 0 && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground flex items-center gap-1">
                <Hash className="h-3 w-3" /> Hashtags
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-6 px-1.5 text-[11px] gap-1"
                onClick={() => copyText(item.hashtags!.map((h) => (h.startsWith("#") ? h : `#${h}`)).join(" "), "tags")}
              >
                {copiedTags ? <Check className="h-3 w-3 text-emerald-500" /> : <Copy className="h-3 w-3" />}
                Copy all
              </Button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {item.hashtags.map((h) => (
                <Badge key={h} variant="secondary" className="text-[10px]">{h}</Badge>
              ))}
            </div>
          </div>
        )}

        <div className="pt-1 mt-auto">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="w-full gap-1.5"
            disabled={platformClipCount === 0}
            onClick={onSelectForPlatform}
          >
            <Plus className="h-3.5 w-3.5" />
            {platformClipCount > 0 ? `Select for ${label} (${platformClipCount})` : `No clips for ${label}`}
          </Button>
        </div>
      </div>
    </TooltipProvider>
  );
}
