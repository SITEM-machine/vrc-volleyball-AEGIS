import type { Rally } from "@vrc-volleyball/domain";
import type { StoredPositioningFrame } from "@vrc-volleyball/domain";

/** ADR 0008, 0139: 規則で足りないときだけ AI。初版は同梱モデル差し替え口。 */
export type ProposalAiPort = {
  refineRally(
    frames: StoredPositioningFrame[],
    draft: Rally,
  ): Promise<Rally | null>;
};

export const noopProposalAi: ProposalAiPort = {
  async refineRally() {
    return null;
  },
};
