# Test set status (v0.9)

The 2025 CCF AIOps Challenge recording was not obtained. Nothing was queried, replayed or scored as test.

- **Source:** `https://www.aiops.cn/gitlab/aiops-live-benchmark/phaseone.git` and `phasetwo.git`, as cloned by the published solutions (MicroRCA-Agent, `src/preprocessing.sh`). No mirror was found on Hugging Face, ModelScope or Zenodo.
- **Result:** every attempt from 2026-11-29 16:50 to 23:31 got HTTP 502 or 504 (nginx gateway errors) on the git endpoint, the project pages and the home page.
  - Port 80 refused connections; port 443 connected, but no backend answered.
  - No login, registration, token or CAPTCHA was ever presented.
- **To retry:** `git clone https://www.aiops.cn/gitlab/aiops-live-benchmark/phaseone.git` (and `phasetwo.git`) into `darius-data/aiops2025/raw/`. Then build the loader and `test_structure.md`, and score once with `scripts/v09_replay.py test`.

Retry log (from `darius-data/aiops2025-fetch.log`):

```
2026-11-29 17:00:07 try 1: project page HTTP 504
2026-11-29 17:11:38 try 2: project page HTTP 504
2026-11-29 17:23:09 try 3: project page HTTP 504
2026-11-29 17:34:39 try 4: project page HTTP 504
2026-11-29 17:46:10 try 5: project page HTTP 504
2026-11-29 17:57:40 try 6: project page HTTP 504
2026-11-29 18:09:11 try 7: project page HTTP 504
2026-11-29 18:20:42 try 8: project page HTTP 504
2026-11-29 18:32:13 try 9: project page HTTP 504
2026-11-29 18:43:44 try 10: project page HTTP 504
2026-11-29 18:55:16 try 11: project page HTTP 504
2026-11-29 19:06:47 try 12: project page HTTP 504
2026-11-29 19:18:17 try 13: project page HTTP 504
2026-11-29 19:29:49 try 14: project page HTTP 504
2026-11-29 19:41:19 try 15: project page HTTP 504
2026-11-29 19:52:50 try 16: project page HTTP 504
2026-11-29 20:04:21 try 17: project page HTTP 504
2026-11-29 20:15:52 try 18: project page HTTP 504
2026-11-29 20:27:22 try 19: project page HTTP 504
2026-11-29 20:38:54 try 20: project page HTTP 504
2026-11-29 20:50:24 try 21: project page HTTP 504
2026-11-29 21:01:57 try 22: project page HTTP 504
2026-11-29 21:13:27 try 23: project page HTTP 504
2026-11-29 21:24:58 try 24: project page HTTP 504
2026-11-29 21:36:30 try 25: project page HTTP 504
2026-11-29 21:48:00 try 26: project page HTTP 504
2026-11-29 21:59:31 try 27: project page HTTP 504
2026-11-29 22:11:02 try 28: project page HTTP 504
2026-11-29 22:22:33 try 29: project page HTTP 504
2026-11-29 22:34:04 try 30: project page HTTP 504
2026-11-29 22:45:35 try 31: project page HTTP 504
2026-11-29 22:57:06 try 32: project page HTTP 504
2026-11-29 23:08:37 try 33: project page HTTP 504
2026-11-29 23:20:07 try 34: project page HTTP 504
2026-11-29 23:31:38 try 35: project page HTTP 504
```
