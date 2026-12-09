/** Handing an agent proposal to the admin screen that carries out its action. */

import type {
  AgentCampaignPayload,
  AgentCorrectionPayload,
  AgentFeedbackReplyPayload,
  AgentProposal,
} from '../../types/api';

export const AGENT_PROPOSALS_QUERY = 'admin-agent-proposals';

/**
 * A proposal opened in its action's own form. The form only prefills: the
 * administrator still edits and sends, and sending accepts the proposal.
 */
export type AgentDraft =
  | { kind: 'campaign'; proposalId: number; payload: AgentCampaignPayload }
  | { kind: 'feedback_reply'; proposalId: number; feedbackId: number; payload: AgentFeedbackReplyPayload }
  | { kind: 'correction_resolution'; proposalId: number; requestId: number; payload: AgentCorrectionPayload };

export interface AgentDraftHandoff<K extends AgentDraft['kind']> {
  draft?: Extract<AgentDraft, { kind: K }> | null;
  /** The action happened (the proposal is accepted) or the admin let the draft go. */
  onDraftDone?: () => void;
}

export function draftFromProposal(proposal: AgentProposal): AgentDraft | null {
  const target = Number(proposal.target_ref);
  switch (proposal.kind) {
    case 'campaign':
      return { kind: 'campaign', proposalId: proposal.id, payload: proposal.payload };
    case 'feedback_reply':
      return Number.isInteger(target)
        ? { kind: 'feedback_reply', proposalId: proposal.id, feedbackId: target, payload: proposal.payload }
        : null;
    case 'correction_resolution':
      return Number.isInteger(target)
        ? { kind: 'correction_resolution', proposalId: proposal.id, requestId: target, payload: proposal.payload }
        : null;
    default:
      return null;
  }
}
