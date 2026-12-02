'use client';

import { useEffect } from 'react';
import Link from 'next/link';
import { AlertCircle, Home, RefreshCw } from 'lucide-react';

export default function AppError({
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
    <div className="p-6 max-w-(--breakpoint-xl) mx-auto">
      <div
        className="rounded-base bg-white px-6 py-14 shadow-card text-center max-w-lg mx-auto my-8"
        role="alert"
      >
        <AlertCircle className="mx-auto mb-3 h-10 w-10 text-crimson" />
        <h1 className="font-display text-2xl font-bold text-ink mb-2">
          เกิดข้อผิดพลาดในการแสดงผล
        </h1>
        <p className="text-sm text-faint mb-6">
          ขออภัย ระบบไม่สามารถแสดงหน้านี้ได้ในขณะนี้ กรุณาลองใหม่อีกครั้ง
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3">
          <button type="button" onClick={reset} className="btn btn-primary gap-2">
            <RefreshCw className="h-4 w-4" />
            ลองอีกครั้ง
          </button>
          <Link href="/dashboard/public" className="btn btn-outline gap-2">
            <Home className="h-4 w-4" />
            กลับหน้าหลัก
          </Link>
        </div>
      </div>
    </div>
  );
}
