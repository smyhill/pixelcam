#pragma once

bool syncCompletedSession(const char *sessionId, bool simulateDrop = false);
void notifyAutomaticSync();
const char *pollAutomaticSync();
void pauseAutomaticSync();
