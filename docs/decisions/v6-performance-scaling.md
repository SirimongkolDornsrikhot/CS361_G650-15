# ADR: V6 – การปรับปรุงประสิทธิภาพและต้นทุนบน Single-EC2 `t3.micro` แทนการเพิ่ม ALB + ASG

- **สถานะ:** Accepted & Verified on Live AWS `t3.micro` (commit `8b42437`, `86b3b1e`)
- **บริบท:** Critical Path ของระบบ (`loadtest/locustfile.py`) ประกอบด้วย 40% `GET /api/v1/activities/`, 40% `GET /api/v1/activities/{id}`, และ 20% `POST /api/v1/feedback/` ทดสอบแบบ StepLoad 12 นาที (`10 → 20 → 40 → 80 users`) โดยมี SLO `P95 <= 800 ms` และ `0% error`

## ปัญหาที่พบจาก Baseline (Before)
- บน AWS `t3.micro` (`https://32.189.5.234.sslip.io`) โค้ดเดิมรัน `uvicorn` เพียง 1 worker, มี N+1 query ใน `feedback.py`, ขาด DB index บน 9 Foreign Keys + คอลัมน์กรองหลัก, ไม่ตั้งค่า SQLAlchemy pool, คืนผล `.all()` ไม่แบ่งหน้า และไม่มี cache สำหรับ public list
- **ผลวัด Before (80 users / 12 นาที):** `15,798` reqs (`21.94 req/s`), Aggregated **P95 = 530 ms / P99 = 1,100 ms**, `GET /activities` P99 = `1,100 ms` (Max `3,427 ms`), `POST /feedback` P99 = `1,200 ms`, **EC2 CPU = 38.8%–39.5%** และ `CPUCreditBalance` ลดจนแตะ `0.0`

## ทางเลือกที่พิจารณา
| ทางเลือก | ค่าใช้จ่ายเพิ่ม/เดือน | ผลลัพธ์และ Trade-offs |
|---|---:|---|
| **A. App + DB Optimization บน `t3.micro` เดิม (เลือกใช้)** | **+\$0** (รวม ~\$13.40/เดือน) | แก้คอขวดที่ต้นเหตุโดยไม่เพิ่ม infra complexity หรือค่า ALB; ต้องคุม RAM/swap ให้เหมาะกับ 2 workers |
| **B. อัปเกรด EC2 เป็น `t3.small`** | +\$7.40/เดือน (รวม ~\$20.80) | ได้ RAM 2 GB แต่ยังไม่แก้ N+1 และ missing indexes |
| **C. ALB + Auto Scaling Group** | +\$25–40/เดือน (รวม ~\$38–55) | รองรับ horizontal scale แต่เกินงบ Learner Lab (พบจริงว่า stack `cs361-scaling-fallback` ที่เปิด ALB ค้างไว้กิน ~\$19.80/เดือน แม้ไม่มีโหลด) |

## การเปลี่ยนแปลงที่ลงมือทำ (commit `8b42437`)
1. แก้ N+1 query ใน `backend/routers/feedback.py` ด้วย `joinedload`
2. เพิ่ม 20 DB indexes ใน `backend/models.py` + `backend/migrate_v6.py` (รันจริงบน PostgreSQL แล้ว)
3. ตั้งค่า SQLAlchemy pool (`pool_pre_ping=True`, `pool_size=10`, `max_overflow=10`, `pool_recycle=1800`) ใน `backend/database.py`
4. เพิ่ม backward-compatible pagination (`limit`/`offset` + `X-Total-Count`) ทั้ง 7 routers และ short-TTL cache (`backend/cache.py`) บน public `GET /api/v1/activities/`
5. ปรับ `backend/Dockerfile` เป็น `uvicorn --workers 2`

## ผลเปรียบเทียบ Before–After (เงื่อนไขเดียวกันบน AWS `t3.micro`)
| Metric (12 นาที, 10→80 users) | Before | After | เปลี่ยนแปลง |
|---|---:|---:|---:|
| Aggregated P50 / P95 | 270 / 530 ms | **240 / 450 ms** | **-11.1% / -15.1%** |
| Aggregated P98 / P99 | 760 / 1,100 ms | **480 / 620 ms** | **-36.8% / -43.6%** |
| `GET /activities` P99 / Max | 1,100 / 3,427 ms | **570 / 976 ms** | **-48.2% / -71.5%** |
| `POST /feedback` P99 / Max | 1,200 / 3,242 ms | **390 / 1,170 ms** | **-67.5% / -63.9%** |
| EC2 CPU ที่ 80 users | 38.8%–39.5% | **25.7%–26.5%** | **-33% CPU** |
| Failures / Extra AWS Cost | 0% / \$0 | **0% / +\$0** | ผ่าน SLO 800 ms |

## ข้อจำกัดที่พบอย่างตรงไปตรงมา
- ระหว่าง ramp-up 80 users ช่วงแรก `POST /auth/login` (80 ครั้ง) มี tail latency พุ่งถึง 11–12 วินาทีจาก burst เข้า Cognito + เขียน `AuditLog` (0 failures)
- ภาพ `loadtest/evidence/fallback-*.png` เดิมเป็นการทดลอง ALB+ASG แยกต่างหาก (ถูกลบ stack `cs361-scaling-fallback` ออกแล้วเพื่อหยุดค่าใช้จ่าย ~\$0.66/วัน) — หลักฐาน V6 อย่างเป็นทางการของระบบคือ `loadtest/results/aws-{before,after}/`
