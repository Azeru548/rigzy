import Link from "next/link";

import { SiteChrome } from "@/components/SiteChrome";

import styles from "./token/[mint]/token.module.css";

export default function NotFound() {
  return (
    <SiteChrome paper>
      <main className={`shell ${styles.state}`}>
        <h1 className={styles.stateTitle}>No page at this address.</h1>
        <p className={styles.stateBody}>
          Rigzy has one analysis route: a Solana mint after <span className="mono">/token/</span>.
        </p>
        <Link className={styles.back} href="/">
          Search a mint
        </Link>
      </main>
    </SiteChrome>
  );
}
