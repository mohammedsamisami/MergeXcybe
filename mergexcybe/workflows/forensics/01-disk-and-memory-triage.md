# Manual Forensics Workflow: Disk & Memory Triage

## 1. Acquire
- `mergexcybe run guymager` - image a disk with MD5/SHA-256 hashing
- Capture RAM using your platform's memory-acquisition tool, then analyse
  it with Volatility below.

## 2. Triage the disk image
- `mergexcybe run fls -r <image.dd>` - list the file system timeline
- `mergexcybe run binwalk <image.dd>` - look for embedded file systems

## 3. Triage memory
- `mergexcybe run vol -f <memory.dmp> windows.pslist` - list running processes
- `mergexcybe run vol -f <memory.dmp> windows.netscan` - review network connections

## 4. Document the chain of custody
Record acquisition hashes, timestamps, and every command run (the
MergeXcybe log database captures this automatically) before drawing any
conclusions.
