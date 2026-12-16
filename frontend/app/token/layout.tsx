import { SiteChrome } from "@/components/SiteChrome";

export default function TokenLayout({ children }: { children: React.ReactNode }) {
  return <SiteChrome paper>{children}</SiteChrome>;
}
