import { useEffect, useRef } from "react";
import { ADS_ENABLED, ADSENSE_CLIENT, ADSENSE_SLOT, IS_DEV } from "./api/config";

export default function HomepageAd() {
  const requestedAd = useRef(false);
  const hasAdConfig = Boolean(ADSENSE_CLIENT && ADSENSE_SLOT);

  useEffect(() => {
    if (!ADS_ENABLED || IS_DEV || !hasAdConfig || requestedAd.current) return;

    requestedAd.current = true;
    if (!document.getElementById("cyberplatform-adsense-script")) {
      const script = document.createElement("script");
      script.id = "cyberplatform-adsense-script";
      script.async = true;
      script.crossOrigin = "anonymous";
      script.src = `https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${encodeURIComponent(ADSENSE_CLIENT)}`;
      document.head.appendChild(script);
    }

    window.adsbygoogle = window.adsbygoogle || [];
    window.adsbygoogle.push({});
  }, [hasAdConfig]);

  if (!ADS_ENABLED || (!IS_DEV && !hasAdConfig)) return null;

  return (
    <section className="home-ad" aria-label="Advertisement">
      <div className="home-ad-heading"><span>ADVERTISEMENT</span><span>SUPPORTS THE SANDBOX</span></div>
      {IS_DEV ? (
        <div className="home-ad-preview" role="note">
          <span>AD SPACE PREVIEW</span>
          <p>A responsive Google ad will appear here after site approval.</p>
        </div>
      ) : (
        <ins
          className="adsbygoogle home-ad-unit"
          style={{ display: "block" }}
          data-ad-client={ADSENSE_CLIENT}
          data-ad-slot={ADSENSE_SLOT}
          data-ad-format="auto"
          data-full-width-responsive="true"
        />
      )}
    </section>
  );
}
