# ADR: V7 – การทบทวน Well-Architected, Edge Hardening, Observability และข้อจำกัดที่ยอมรับ

- **สถานะ:** Accepted & Deployed (commits `b29fae1`, `f066145`, `71008b9`, `4d31b3d`)
- **บริบท:** ก่อนส่งมอบ V7 Integrated System ทีมได้ทบทวนสถาปัตยกรรมตาม AWS Well-Architected Framework ทั้ง 6 Pillars และอุดช่องโหว่สำคัญที่ตรวจพบจาก V5/V6

## การตัดสินใจหลักใน V7
1. **ปิดพอร์ต `8000` และ `3000` จากอินเทอร์เน็ต (`infra/new-account/stack.yaml`, `deploy.sh`):**
   - บังคับให้ทราฟฟิกทั้งหมดเข้าผ่าน Caddy `:80/:443` เท่านั้น (`PORT_8000_CLOSED_OK`, `PORT_3000_CLOSED_OK`) และย้าย health check ใน `deploy.sh` ไปตรวจผ่าน `127.0.0.1` / `https://32.189.5.234.sslip.io`
   - เพิ่ม Security Headers ใน `Caddyfile`: `Content-Security-Policy`, `X-Frame-Options: DENY`, `Permissions-Policy`, `HSTS`, `nosniff`
2. **Application Security & Auditability (`backend/rate_limit.py`, `logging_config.py`, `routers/auth.py`):**
   - เพิ่ม proxy-aware Rate Limit บน `/api/v1/auth/login` พร้อมแสดงข้อความภาษาไทยเมื่อโดน HTTP `429` ใน Frontend (`/login`)
   - เพิ่ม Structured JSON Logging + `X-Request-ID` และบันทึก `AuditLog` สำหรับ login / failed login / logout
3. **Reliability & Container Hardening (`backend/Dockerfile`, `frontend/Dockerfile`, `deploy.sh`, `documents.py`, `imports_service.py`):**
   - เปลี่ยนทั้งสอง Dockerfile ให้รันแบบ non-root (`appuser` / `node`) + `HEALTHCHECK`
   - เพิ่ม `:previous` image rollback และ `docker image prune` ใน `deploy.sh`
   - เปลี่ยนดาวน์โหลด PDF เป็น `StreamingResponse` ไม่ buffer ไฟล์ 10 MB เต็มก้อนใน RAM
   - เพิ่ม Startup Recovery เปลี่ยน `ImportBatch` ที่ค้าง `processing` เป็น `failed`
   - เพิ่ม Next.js `error.tsx`, `global-error.tsx`, `loading.tsx`
4. **Observability & Cost Governance (`stack.yaml`):**
   - เพิ่ม `AWS::Logs::LogGroup` (retention 14 วัน) และ `AWS::CloudWatch::Dashboard` (`cs361-overview`) แทน Dashboard เดิมเพื่อให้อยู่ในโควตา Free Tier (<=3 dashboards)

## Trade-offs และข้อจำกัดที่ยอมรับ (Known Limitations & Future Work)
- **Single-EC2 / Single-AZ SPOF & Learner Lab Session:** ยอมรับเพื่อคุมงบให้อยู่ใน ~\$13.40/เดือน ภายใต้ Learner Lab ชดเชยด้วย Daily S3 Backup + Restore 23s และ `:previous` rollback — แผน Production จริงคือแยก ALB + ASG + Multi-AZ RDS + Redis
- **JWT ใน `sessionStorage`:** คงไว้เพื่อลดความซับซ้อนของ CSRF (หมดอายุใน 60 นาที + `RevokedToken` เมื่อ logout) — แผนระยะถัดไปคือย้ายเป็น `HttpOnly; Secure; SameSite=Lax` cookie BFF + เปิด Cognito MFA
- **Real User Testing:** ยังไม่ได้เก็บผลทดสอบจากผู้ใช้จริงภายนอก (บันทึกไว้เป็น Known Limitation อย่างตรงไปตรงมา ไม่ปลอมแปลงหลักฐาน)

## หลักฐานอ้างอิง
- [V7 AWS Architecture Diagram](../architecture/v7-deploy-architecture.png)
- [Master Evidence Index](../evidence/evidence-index.md)
