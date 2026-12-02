'use client';

import { useEffect } from 'react';
import { Sarabun } from 'next/font/google';
import { AlertCircle, Home, RefreshCw } from 'lucide-react';
import './globals.css';

const sarabun = Sarabun({
  weight: ['400', '500', '600', '700', '800'],
  subsets: ['thai', 'latin'],
  display: 'swap',
  variable: '--font-sarabun',
});

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <html lang="th" className={sarabun.variable}>
      <body className="bg-paper text-ink flex flex-col min-h-screen items-center justify-center p-6">
        <div
          className="max-w-md w-full rounded-base bg-white px-6 py-12 shadow-card text-center"
          role="alert"
        >
          <AlertCircle className="mx-auto mb-3 h-10 w-10 text-crimson" />
          <h1 className="font-display text-2xl font-bold text-ink mb-2">
            เกิดข้อผิดพลาดของระบบ
          </h1>
          <p className="text-sm text-faint mb-6">
            ขออภัย ระบบขัดข้องชั่วคราว กรุณาลองใหม่อีกครั้งหรือกลับไปหน้าหลัก
          </p>
          <div className="flex flex-wrap items-center justify-center gap-3">
            <button type="button" onClick={reset} className="btn btn-primary gap-2">
              <RefreshCw className="h-4 w-4" />
              ลองอีกครั้ง
            </button>
            <a href="/dashboard/public" className="btn btn-outline gap-2">
              <Home className="h-4 w-4" />
              กลับหน้าหลัก
            </a>
          </div>
        </div>
      </body>
    </html>
  );
}
