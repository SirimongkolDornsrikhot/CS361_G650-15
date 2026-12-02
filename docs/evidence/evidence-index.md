# Master Evidence Index (V1–V7) — PCSMS (CS361 Topic 7)

ตารางนี้รวบรวมหลักฐานตรวจสอบได้ทั้งหมดของระบบ **PCSMS** สำหรับอ้างอิงด้วยรหัส `[E01]`–`[E16]` ใน **Final Report (PDF)** และ **Evidence Station (Well-Architected Evidence Hunt)**

| Evidence ID | หมวด / Version | รายละเอียดหลักฐาน | ไฟล์ / แหล่งอ้างอิงใน Repository |
|---|---|---|---|
| **[E01]** | V7 Architecture | แผนภาพสถาปัตยกรรม AWS V7 (Official AWS Icons, Components, Data Flow, 3 Trust Boundaries) | [v7-deploy-architecture.png](../architecture/v7-deploy-architecture.png) · [SVG](../architecture/v7-deploy-architecture.svg) |
| **[E02]** | Architecture Evolution | บันทึกการตัดสินใจ (ADRs) ครบ V1–V7 (12 ไฟล์ รวม V4, V6, V7) | [docs/decisions/](../decisions/) (`v1-*` .. `v7-well-architected-tradeoffs.md`) |
| **[E03]** | V1–V4 Working System | Backend 19 ORM Models, 15 Routers, Frontend 22 Pages, Live URL `https://32.189.5.234.sslip.io` | `backend/models.py`, `backend/main.py`, `frontend/src/app/` |
| **[E04]** | Automated Tests (Backend) | `pytest` ผ่าน **798 passed, 6 skipped, 0 failed** (รวม V6 perf/pool/migration & V7 rate-limit/audit/logging/streaming) | `backend/tests/` (42+ ไฟล์), `.github/workflows/ci.yml` |
| **[E05]** | Automated Tests (Frontend) | `npm run test:scope` PASS, `npm run build` PASS, Playwright E2E (`error-handling.cjs`, `v3-functional.cjs`, `v3-pages.cjs`) | `frontend/tests/`, `.github/workflows/ci.yml` |
| **[E06]** | V5 IaC Templates | CloudFormation 3 Stacks (`stack.yaml`, `cognito.yaml`, `backup.yaml`) + Policy-as-Code `.cfn-guard/rules.guard` | `infra/new-account/{stack,cognito,backup}.yaml`, `.cfn-guard/rules.guard` |
| **[E07]** | V5 Reproducible Recreate | สร้างระบบใหม่ตั้งแต่ศูนย์ 2 รอบ: **7m59s** / **6m35s**, `teardown --yes --purge` **179s** | [v5-8-recreate.txt](v5/v5-8-recreate.txt) · [v5-baseline.md](v5-baseline.md) |
| **[E08]** | V5 Drift & Backup/Restore | Drift Detection `MODIFIED → IN_SYNC`, Daily S3 Backup + Restore ทดสอบสำเร็จใน **23s**, Backup Alarm → SNS | [v5-7-drift.txt](v5/v5-7-drift.txt) · [v5-6-restore.txt](v5/v5-6-restore.txt) · [v5-6-alert.txt](v5/v5-6-alert.txt) |
| **[E09]** | V5/V7 Infra CI & Rollback | `infra.yml` ตรวจครบทั้ง 3 stacks (`cfn-lint`, `cfn-guard`, `bash -n`) + `deploy.sh` รองรับ `:previous` rollback และ `docker image prune` | `.github/workflows/infra.yml`, `infra/new-account/deploy.sh` |
| **[E10]** | V6 Before Baseline (AWS) | Locust StepLoad 12 นาที (`10→80 users`) บน AWS `t3.micro` ก่อนแก้: P95 `530 ms`, P99 `1,100 ms`, EC2 CPU `39.5%`, 0 failures | `loadtest/results/aws-before/{before_stats.csv,before_stats_history.csv,ec2-cpu.tsv}` |
| **[E11]** | V6 After Optimization (AWS) | Locust StepLoad 12 นาที (`10→80 users`) บน AWS `t3.micro` หลังแก้ (`8b42437`): **P95 `450 ms`, P99 `620 ms` (-43.6%), EC2 CPU `26.5%` (-33%), 0 failures, +\$0/เดือน** | `loadtest/results/aws-after/{after_stats.csv,after_stats_history.csv,ec2-cpu.tsv}` |
| **[E12]** | V6 Code & Cost Analysis | แก้ N+1 (`feedback.py`), 20 DB indexes (`migrate_v6.py`), DB pool, pagination 7 routers, TTL cache, 2 workers + เทียบ Cost (`t3.micro` vs `t3.small` vs ALB+ASG) | [v6-performance-scaling.md](../decisions/v6-performance-scaling.md), commit `8b42437` |
| **[E13]** | V7 Security Hardening | ปิดพอร์ต `8000`/`3000` (`0.0.0.0/0`), Caddy `CSP`/`X-Frame-Options`/`Permissions-Policy`/`HSTS`, Rate Limit `/auth/login`, Non-root Dockerfiles | `infra/new-account/{stack.yaml,Caddyfile}`, `backend/rate_limit.py`, `{backend,frontend}/Dockerfile` |
| **[E14]** | V7 Observability & Reliability | Structured JSON Logging + `X-Request-ID`, Auth `AuditLog`, CloudWatch LogGroup & Dashboard `cs361-overview`, Stale `ImportBatch` recovery, Streaming PDF, Frontend `error.tsx` | `backend/logging_config.py`, `backend/main.py`, `frontend/src/app/{error,global-error,loading}.tsx` |
| **[E15]** | AWS Cost Hygiene | ตรวจสอบและลบ stack ค้าง `cs361-scaling-fallback` (หยุดค่า ALB รั่ว ~\$19.80/เดือน) และรวม Dashboard ให้ไม่เกิน Free Tier | [v6-performance-scaling.md](../decisions/v6-performance-scaling.md) |
| **[E16]** | Known Limitations & Process | บันทึกข้อจำกัดอย่างตรงไปตรงมา (ไม่มี Real User Testing, Single-EC2 SPOF, `sessionStorage` JWT) และประวัติ Git Atomic Commits (`8b42437`–`4d31b3d`) | [v7-well-architected-tradeoffs.md](../decisions/v7-well-architected-tradeoffs.md), `git log` |
