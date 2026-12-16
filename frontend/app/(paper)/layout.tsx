import { SiteChrome } from "@/components/SiteChrome";

export default function PaperLayout({ children }: { children: React.ReactNode }) {
  return <SiteChrome paper>{children}</SiteChrome>;
}
