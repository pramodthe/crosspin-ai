"use client";
/**
 * Rule actions shared by the Checklist and Knowledge views: switch a rule
 * on or off, confirm it, remove it.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/hooks";
import type { RuleOut } from "@/lib/api/types";
import { Button } from "@/components/ui/primitives";
import { addedByPerson } from "./checklist";
import { errorMessage } from "./upload-flow";

/** Refetch what depends on the rules: the lists and each agent's rule count. */
export function useRuleInvalidation(projectId: string): () => void {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: qk.ruleLists(projectId) });
    void queryClient.invalidateQueries({ queryKey: qk.agents(projectId) });
  };
}

/**
 * Mutations for one rule.
 *
 * Returns:
 *     `patch` (enable, disable or confirm), `remove`, and `error`: the reason
 *     the last one failed, or null.
 */
export function useRuleActions(rule: RuleOut, projectId: string) {
  const invalidate = useRuleInvalidation(projectId);
  const patch = useMutation({ mutationFn: (body: { enabled?: boolean; confirmed?: boolean }) => api.patchRule(rule.id, body), onSuccess: invalidate });
  const remove = useMutation({ mutationFn: () => api.deleteRule(rule.id), onSuccess: invalidate });
  const error = patch.error ? errorMessage(patch.error) : remove.error ? errorMessage(remove.error) : null;
  return { patch, remove, error };
}

/**
 * What an unconfirmed rule will do, with Confirm and (for rules a person or
 * a document added; built-in rules can only be switched off) Remove. Shown
 * wherever an unconfirmed rule is listed.
 */
export function ConfirmRule({ rule, actions }: { rule: RuleOut; actions: ReturnType<typeof useRuleActions> }) {
  const { patch, remove } = actions;
  return (
    <div className="rounded-control bg-warn-soft px-2.5 py-2 text-[13px] leading-snug">
      <p className="text-ink">{rule.interpretation || "No interpretation yet."}</p>
      {rule.dry_run_count != null ? (
        <p className="mt-1 text-muted">
          On the current set it would raise <span className="font-semibold text-ink tabular-nums">{rule.dry_run_count}</span> {rule.dry_run_count === 1 ? "issue" : "issues"}.
        </p>
      ) : null}
      <div className="mt-2 flex gap-1.5">
        <Button size="xs" variant="primary" busy={patch.isPending} onClick={() => patch.mutate({ confirmed: true })}>
          Confirm
        </Button>
        {rule.source !== "built_in" || addedByPerson(rule) ? (
          <Button size="xs" variant="ghost" busy={remove.isPending} onClick={() => remove.mutate()}>
            Remove
          </Button>
        ) : null}
      </div>
    </div>
  );
}
