# Logs live only in memory; background output is discarded

Users should not be left with a permanent record of their work on their machine, and Transcripts contain private code. cc-reader therefore keeps its log as an in-memory ring buffer (last 500 lines) shown in the page, writes no log files, and discards stdout/stderr when started in the background by a hook, which also keeps it out of the systemd journal. Diagnosing a crash after the fact is harder as a result; run the server in the foreground to see its output while debugging.
