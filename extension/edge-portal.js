"use strict";

if (isMicrosoftEdge()) runCampusPortal((message) => chrome.runtime.sendMessage(message));
