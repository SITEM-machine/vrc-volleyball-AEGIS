import {
  isMatchIncomplete,
  missingRequiredMatchFiles,
} from "@vrc-volleyball/domain";
import type { DiscoveredMatch } from "./discovered-match.js";

export function mapDiscoveryToCompleteness(d: DiscoveredMatch) {
  const missing = missingRequiredMatchFiles({
    hasMarker: d.hasMarker && d.record !== null,
    hasOverheadVideo: d.hasOverheadVideo,
    hasSideVideo: d.hasSideVideo,
  });
  return {
    incomplete: isMatchIncomplete({
      hasMarker: d.hasMarker && d.record !== null,
      hasOverheadVideo: d.hasOverheadVideo,
      hasSideVideo: d.hasSideVideo,
    }),
    missing,
  };
}
