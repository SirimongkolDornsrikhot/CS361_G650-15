# ADR: V4 – PostgreSQL บน EC2, Batch Import แบบ Preview/Commit/Rollback และ Renewal Lifecycle

- **สถานะ:** Accepted (ใช้งานตั้งแต่ V4 และคงอยู่ถึง V7)
- **บริบท:** ใน V4 ระบบต้องรองรับข้อมูลจากหลายแหล่ง (FR6/FR10 เช่น ข้อมูลสหกิจศึกษา CSV/XLSX), การสรุปผลและรายงานระดับหลักสูตร (FR8/FR9), และการติดตามการต่ออายุข้อตกลง MoU/MoA (FR3) ภายใต้งบประมาณ AWS Learner Lab (\$50)

## ปัญหาและทางเลือกที่พิจารณา
1. **ฐานข้อมูล:**
   - *ทางเลือก A (V2–V3 เดิม):* Amazon RDS PostgreSQL (~$15–25/เดือน เฉพาะ DB และกินเครดิต Learner Lab สูงกว่า 1,000 ชม. ในช่วงต.ค.–พ.ย.)
   - *ทางเลือก B (เลือกใช้):* PostgreSQL 16 Docker Container บน EC2 เครื่องเดียวกับ API (`--memory 300m`, volume บน EBS 20 GB เข้ารหัส + Daily S3 Backup ใน V5)
2. **การนำเข้าข้อมูลจากระบบอื่น (FR10):**
   - *ทางเลือก A:* เชื่อมต่อ API แบบ Real-time กับระบบสหกิจศึกษา (ยังไม่มี API ปลายทางจริงและเพิ่ม coupling)
   - *ทางเลือก B (เลือกใช้):* Batch Import ไฟล์ CSV/XLSX แบบ **Preview → Commit → Rollback** (`backend/routers/imports.py`, `models.ImportBatch`) พร้อม CSV Export ที่กันสูตรอันตราย (`_csv_safe` ใน `backend/routers/exports.py`)

## เหตุผลและ Trade-offs
- **ลดค่าใช้จ่ายรวมลงเหลือ ~\$13.40/เดือน** และควบคุม schema migration ได้ต่อเนื่อง (`migrate_v2.py`–`migrate_v6.py`)
- **Trade-off ที่ยอมรับ:** PostgreSQL บน EC2 เดียวไม่มี Multi-AZ failover และ `BackgroundTasks` ใน `imports.py` อาจค้าง `processing` หาก container restart กลางคัน → **ชดเชยใน V5/V7** ด้วย Daily S3 Backup + Restore 23 วินาที (`v5-6-restore.txt`) และ Startup Stale Import Recovery (`backend/imports_service.py`, commit `b29fae1`)

## หลักฐานอ้างอิง
- `backend/routers/{imports,exports,insights,renewals,improvements}.py`
- `backend/models.py` (`ImportBatch`, `Document.renews_document_id`, `Outcome`, `Improvement`)
- `docs/architecture/v4-architecture.md`
