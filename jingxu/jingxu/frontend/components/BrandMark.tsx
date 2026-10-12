import Image from 'next/image';
import { PRODUCT_ICON } from '@/config/brand';

export default function BrandMark({ className = '' }: { className?: string }) {
  return (
    <Image
      src={PRODUCT_ICON}
      alt=""
      aria-hidden="true"
      width={36}
      height={36}
      unoptimized
      className={`inline-block shrink-0 ${className}`}
    />
  );
}
