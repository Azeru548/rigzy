import styles from "./DataAttribution.module.css";

/**
 * CoinGecko attribution for data shown from the CoinGecko API.
 * Text per the CoinGecko attribution guide for Solana onchain data.
 * It states the data source only. It does not imply endorsement or partnership.
 */
export function DataAttribution({ className }: { className?: string }) {
  return (
    <p className={`${styles.credit} ${className ?? ""}`}>
      <a
        className={styles.link}
        href="https://www.coingecko.com/en/api"
        target="_blank"
        rel="noopener noreferrer"
      >
        Powered by Coingecko API
      </a>
    </p>
  );
}
