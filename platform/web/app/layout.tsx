import type { Metadata, Viewport } from "next";
import "@majidh1/jalalidatepicker/dist/jalalidatepicker.min.css";
import "./globals.css";
import "@fortawesome/fontawesome-free/css/all.min.css";
// Self-hosted Vazirmatn: the desktop exe must work offline, so the CDN link
// below is desktop-excluded and this import carries both builds instead.
import "vazirmatn/Vazirmatn-Variable-font-face.css";
import Providers from "@/components/Providers";
import Analytics from "@/components/Analytics";
import ReferralCapture from "@/components/ReferralCapture";
import { IS_DESKTOP } from "@/lib/build-target";

const GTM_ID = (process.env.NEXT_PUBLIC_GTM_ID || "GTM-55PWGX3R").trim();

export const metadata: Metadata = {
  title: "بیدار | bidar",
  applicationName: "bidar",
  description: "بیدار — پلتفرم چندکاناله CRM واتساپ و دیوار",
  metadataBase: new URL("https://bidar-app.ir"),
  verification: {
    google: "G5wWGUDTCl8qJ89bBk7E9ZMh_ZJsE6uYshGemSItNFE"
  },
  robots: {
    index: false,
    follow: false,
    googleBot: { index: false, follow: false }
  },
  manifest: "/favicons/site.webmanifest?v=20261122",
  appleWebApp: {
    capable: true,
    title: "بیدار",
    statusBarStyle: "black-translucent"
  },
  openGraph: {
    type: "website",
    locale: "fa_IR",
    siteName: "بیدار",
    title: "بیدار | bidar",
    description: "بیدار — پلتفرم چندکاناله CRM واتساپ و دیوار",
    url: "https://bidar-app.ir",
    images: [
      {
        url: "/favicons/android-chrome-512x512.png?v=20261122",
        width: 512,
        height: 512,
        alt: "نشان بیدار"
      }
    ]
  },
  twitter: {
    card: "summary_large_image",
    title: "بیدار | bidar",
    description: "بیدار — پلتفرم چندکاناله CRM واتساپ و دیوار",
    images: ["/favicons/android-chrome-512x512.png?v=20261122"]
  },
  icons: {
    icon: [
      { url: "/favicon.ico?v=20261122" },
      { url: "/favicons/favicon-16x16.png?v=20261122", sizes: "16x16", type: "image/png" },
      { url: "/favicons/favicon-32x32.png?v=20261122", sizes: "32x32", type: "image/png" },
      {
        url: "/favicons/android-chrome-192x192.png?v=20261122",
        sizes: "192x192",
        type: "image/png"
      },
      {
        url: "/favicons/android-chrome-512x512.png?v=20261122",
        sizes: "512x512",
        type: "image/png"
      }
    ],
    apple: [{ url: "/favicons/apple-touch-icon.png?v=20261122", sizes: "180x180" }],
    shortcut: "/favicon.ico?v=20261122"
  }
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f7f6fb" },
    { media: "(prefers-color-scheme: dark)", color: "#0b0912" }
  ],
  colorScheme: "light dark",
  viewportFit: "cover",
  width: "device-width",
  initialScale: 1
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="fa" dir="rtl">
      <head>
        {!IS_DESKTOP && (
          <>
            <script async src={`https://www.googletagmanager.com/gtm.js?id=${GTM_ID}`} />
            <script
              dangerouslySetInnerHTML={{
                __html: `window.dataLayer = window.dataLayer || [];function gtag(){dataLayer.push(arguments);}gtag('js', new Date());`
              }}
            />
          </>
        )}
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var d=window.matchMedia("(prefers-color-scheme: dark)").matches;var c=d?"#000000":"#f5f5f7";var m=document.querySelector('meta[name="theme-color"]');if(m)m.setAttribute("content",c);else{m=document.createElement("meta");m.name="theme-color";m.content=c;document.head.appendChild(m)}}catch(e){}if("serviceWorker"in navigator){navigator.serviceWorker.getRegistrations().then(function(rs){rs.forEach(function(r){r.unregister()})})}})()`
          }}
        />
      </head>
      <body>
        <Providers>{children}</Providers>
        <ReferralCapture />
        {!IS_DESKTOP && <Analytics />}
      </body>
    </html>
  );
}
