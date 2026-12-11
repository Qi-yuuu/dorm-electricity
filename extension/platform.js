"use strict";

function isMicrosoftEdge() {
  return navigator.userAgentData?.brands?.some(({brand}) => brand === "Microsoft Edge") ||
    /\bEdg\//.test(navigator.userAgent);
}
