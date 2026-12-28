#pragma once

bool syncCompletedSession(const char *sessionId, bool simulateDrop = false);
void notifyAutomaticSync();
void pollAutomaticSync();
void pauseAutomaticSync();
