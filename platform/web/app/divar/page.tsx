"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Button } from "@/components/ui/Button";
import { Badge, Card, EmptyState } from "@/components/ui/Card";
import { Modal } from "@/components/ui/Modal";
import { ActionSheet, type ActionSheetItem } from "@/components/ui/ActionSheet";
import { Switch } from "@/components/ui/Switch";
import { PageLoading } from "@/components/ui/Spinner";
import { SearchSelect } from "@/components/ui/SearchSelect";
import { IconPlus } from "@/components/ui/Icons";
import { asciiDigits, type ChannelAccount } from "@/components/channels/shared";
import { squash, tokens } from "@/lib/persian";
import { api } from "@/lib/api";
import { useMutation } from "@/lib/useApi";
import { useToast } from "@/components/ui/Toast";

/**
 * دیوار — one screen for every Divar number an org has.
 *
 * The list is aggregated on purpose (a customer runs several numbers and does not want to switch context to
 * check them), so each row carries its number and the filter is a control, not a route. Two confirm dialogs
 * exist because Divar has two different moments: submitting an ad is free and only creates an order, while
 * paying it is irreversible — the money gate therefore repeats the amount back instead of trusting a click.
 */

type DivarAd = {
  id: string;
  account_id: string;
  status: string;
  title: string;
  description: string;
  category: string;
  price: number;
  city_id: number;
  district_id: number;
  latitude: number;
  longitude: number;
  attributes: Record<string, unknown>;
  // strings before the first walk, {path} tokens after it — the connector accepts both back
  photos: (string | { path?: string })[];
  contact: Record<string, unknown>;
  page: number;
  step_label: string;
  blockers: string[];
  tariff_amount: number;
  tariff_note: string;
  post_token: string;
  manage_token: string;
  ad_url: string;
  divar_state: string;
  state_checked_at: string | null;
  paid_toman: number;
  paid_at: string | null;
  needs: Need[];
  cost_ids: (number | string)[];
  error: string;
  created_at: string | null;
  updated_at: string | null;
};

/** One question the wizard asked and the panel has no static input for. */
type Need = {
  key: string;
  title: string;
  ftype?: string;
  wtype?: string;
  required?: boolean;
  options?: { value: string; display: string }[];
  allowed?: string[];
  min_length?: number | null;
  max_length?: number | null;
  message?: string;
  supports?: boolean;
};

type WalletRow = {
  account_id: string;
  label: string;
  phone: string;
  hosting: string;
  pairing_state: string;
  online: boolean;
  wallet_toman: number;
  wallet_checked_at: string | null;
  ads_live: number;
  ads_awaiting_payment: number;
  owed_toman: number;
};

type City = {
  id: number;
  name: string;
  slug: string;
  parent: number;
  latitude: number;
  longitude: number;
};

type District = { id: number; name: string; latitude: number; longitude: number };

type Leaf = { slug: string; name: string; path: string };

const STATUS_FA: Record<string, string> = {
  queued: "در صف",
  preparing: "در حال آماده‌سازی",
  needs_input: "نیازمند پاسخ",
  awaiting_confirm: "آمادهٔ ارسال",
  publishing: "در حال ارسال",
  awaiting_payment: "منتظر پرداخت",
  paying: "در حال پرداخت",
  published: "منتشر شده",
  archived: "خارج از دیوار",
  failed: "ناموفق",
  cancelled: "لغوشده"
};

const STATUS_TONE: Record<string, "default" | "accent" | "success" | "danger"> = {
  queued: "default",
  preparing: "accent",
  needs_input: "accent",
  awaiting_confirm: "accent",
  publishing: "accent",
  awaiting_payment: "danger",
  paying: "accent",
  published: "success",
  archived: "default",
  failed: "danger",
  cancelled: "default"
};

type FilterId = "all" | "live" | "flight" | "payment" | "problem" | "rest";

const FILTERS: { id: FilterId; label: string }[] = [
  { id: "all", label: "همه" },
  { id: "flight", label: "در جریان" },
  { id: "payment", label: "منتظر پرداخت" },
  { id: "live", label: "منتشر شده" },
  { id: "problem", label: "مشکل‌دار" },
  { id: "rest", label: "بایگانی‌شده" }
];

const IN_FLIGHT = new Set(["queued", "preparing", "needs_input", "awaiting_confirm", "publishing", "paying"]);
// Only these move without a click; needs_input waits on the operator, so it must not keep a timer alive.
const POLLING = new Set(["queued", "preparing", "publishing", "paying"]);
const PROBLEM = new Set(["failed"]);
const REST = new Set(["archived", "cancelled"]);

function statusGroup(status: string): FilterId {
  if (status === "published") return "live";
  if (status === "awaiting_payment") return "payment";
  if (PROBLEM.has(status)) return "problem";
  if (REST.has(status)) return "rest";
  if (IN_FLIGHT.has(status)) return "flight";
  return "all";
}

const MAX_PHOTOS = 8;
/** Rows move only when a connector ticks (20 s), so a faster poll just spends bandwidth. */
const POLL_MS = 8000;

function faNum(n: number) {
  return (Number.isFinite(n) ? n : 0).toLocaleString("fa-IR");
}

function toman(n: number) {
  return `${faNum(Math.max(0, Math.round(n || 0)))} تومان`;
}

/** API datetimes are naive UTC; without the Z the browser paints them in local time twice-removed. */
function stamp(value?: string | null) {
  if (!value) return "";
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("fa-IR", { dateStyle: "short", timeStyle: "short" }).format(d);
}

function optionLabel(opt: unknown): { value: string; display: string } {
  if (opt && typeof opt === "object") {
    const o = opt as { value?: unknown; display?: unknown };
    const value = String(o.value ?? "");
    return { value, display: String(o.display || value) };
  }
  const value = String(opt ?? "");
  return { value, display: value };
}

/** Downscale before the data URL goes anywhere: eight phone photos raw would be tens of MB of JSON. */
async function fileToDataUrl(file: File): Promise<string> {
  const raw = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("تصویر خوانده نشد"));
    reader.readAsDataURL(file);
  });
  return new Promise<string>((resolve) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, 1080 / Math.max(img.width || 1, img.height || 1));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round((img.width || 1) * scale));
      canvas.height = Math.max(1, Math.round((img.height || 1) * scale));
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        resolve(raw);
        return;
      }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      resolve(canvas.toDataURL("image/jpeg", 0.72));
    };
    img.onerror = () => resolve(raw);
    img.src = raw;
  });
}

/** The pickers mount a slice of the catalog, but the row\'s own value has to be inside that slice —
    otherwise an ad whose city sits past the head of the list reads as uncategorised everywhere else. */
function withSelected<T>(list: T[], isMine: (item: T) => boolean, limit: number): T[] {
  const head = list.slice(0, limit);
  const mine = list.find((item) => isMine(item) && !head.includes(item));
  return mine ? [mine, ...head] : head;
}

/**
 * What operators type for each of Divar's 192 leaf categories.
 *
 * The catalog is complete and bookish: a laptop ad belongs to «رایانه همراه», a repair job to
 * «رایانه‌ای و موبایل» — Divar has no «تعمیر لپ‌تاپ» category at all, and no endpoint searches the
 * tree (`?q=` on it is ignored). So the gap is vocabulary, and it is closed here rather than by
 * inventing categories the submit page would refuse.
 */
const CATEGORY_WORDS: Record<string, string> = {
  "CCTV": "دوربین مداربسته دزدگیر",
  "accessories": "لوازم جانبی حیوان",
  "accounting-and-finance": "حسابداری مالیات اظهارنامه بیمه ثبت شرکت وکالت مشاوره حقوقی تنظیم قرارداد وام دادخواست چک",
  "accounting-finance-legal": "استخدام حسابدار مالی حقوقی",
  "administration-and-hr": "استخدام کارمند اداری منشی منابع انسانی",
  "air-conditioning-fan-coil": "کولر گازی اسپلیت",
  "apartment-rent": "رهن اجاره آپارتمان کرایه خانه مسکونی",
  "apartment-sell": "فروش آپارتمان خرید خانه مسکونی",
  "artificial-flower": "گل مصنوعی",
  "ball-sports": "فوتبال والیبال بسکتبال",
  "barbershop-and-beautysalon": "تجهیزات آرایشگاه صندلی مانیکور",
  "batch": "عمده فروش عمده",
  "bathroom-accessories": "لوازم حمام",
  "beauty-and-haircare": "آرایشگاه آرایشگر مژه کاشت مو ناخن کاشت آرایش عروس مردانه ماساژ مراقبت پوست لیزر",
  "bed-pillow-blanket": "پتو بالش رختخواب",
  "bed-service": "تخت خواب سرویس خواب",
  "bed-sheet": "روتختی تخت",
  "bicycle": "دوچرخه اسکوتر اسکیت",
  "birds": "مرغ طوطی کبوتر",
  "boat": "قایق",
  "bookcase-shelf": "کتابخانه شلف قفسه",
  "buffet-showcases": "بوفه ویترین کنسول",
  "building-equipment": "مصالح سیمان آجر گچ عایق کاشی",
  "bus-metro-train": "بلیت قطار اتوبوس مترو",
  "cafe-and-restaurant": "تجهیزات کافی شاپ ماشین قهوه یخ ساز",
  "camera-camcoders": "دوربین عکاسی کانن نیکون دوربین فیلمبرداری",
  "camping-outdoor": "چادر کوهنوردی کمپینگ",
  "car-and-motor": "تعمیر خودرو تعمیرگاه تعویض روغن صافکاری نقاشی خودرو باتری خودرو تعمیر موتورسیکلت آپشن خودرو",
  "care-health-beauty": "استخدام پرستار beautysalon درمانی",
  "carpet": "فرش ماشینی دستباف",
  "cat": "گربه حیوان خانگی",
  "catering": "تالار عروسی تشریفاتی کترینگ مراسم تولد جشن مناسبت پذیرایی تالار اجاره",
  "chair-bench": "صندلی نیمکت",
  "chandeliers": "لوستر آویز",
  "child-car-seat": "صندلی ماشین بچه تخت بچه",
  "childrens-clothing-and-shoe": "لباس بچه کفش بچه",
  "childrens-furniture": "اثاثیه بچه",
  "classic": "ماشین کلاسیک قدیمی",
  "cleaning": "نظافت نظافتچی کارگر نظافت منزل قالیشویی مبل شویی راه پله نظافت ساختمان",
  "cleaning-supplies": "مواد شوینده دستمال کاغذی",
  "clothes-rack": "بندرخت رخت آویز",
  "clothing": "لباس مانتو شلوار لباس زنانه",
  "coin-stamp": "سکه تمبر اسکناس کلکسیونی",
  "computer-and-it": "استخدام برنامه نویس آیتی پشتیبانی شبکه",
  "computer-and-mobile": "تعمیر لپ تاپ تعمیر موبایل تعمیر کامپیوتر نصب ویندوز نرم افزار سخت افزار سرویس گوشی تعمیر تبلت بازیابی اطلاعات",
  "concert": "کنسرت بلیت",
  "conference-meeting": "گردهمایی همایش نمایشگاه",
  "construction-craft": "استخدام مهندس معماری عمران کارگر ساختمان",
  "container-organizers": "آبچکان نظم دهنده",
  "containers": "ظروف یکبار مصرف",
  "cooking-utensils": "قابلمه تابه ظرف",
  "crafts": "صنایع دستی سفال",
  "craftsmen": "تعمیرات تعمیرگاه برقکار برق کشی لوله کش نقاشی کاشی کابینت مبلمان تعمیر یخچال تعمیر پکیج تعمیر کولر اسباب کشی نصاب نصب آنتن",
  "curtains-table-cover": "پرده",
  "desk": "میز تحریر میز کامپیوتر",
  "desktops": "کامپیوتر کیس سیستم دسکتاپ mac mini",
  "detergent-tissue": "شوینده",
  "dining-table": "میز ناهارخوری میز غذاخوری",
  "dishwasher": "ظرفشویی ماشین ظرفشویی",
  "diving-watersports": "غواصی شنا",
  "dog": "سگ حیوان خانگی",
  "drink-maker": "قهوه ساز چای ساز سماور کتری برقی",
  "drums-percussion": "درام پرکاشن تنبک",
  "education": "استخدام معلم مدرسه",
  "educational": "کتاب آموزشی کمک درسی",
  "events-sports": "رویداد ورزشی",
  "fan-ventilator-humidifier": "پنکه",
  "farm-animals": "طوطی مرغ بوقلمون دام",
  "figurines": "مجسمه",
  "fish": "آکواریوم ماهی",
  "fishing": "ماهیگیری",
  "food-and-drink": "خوراکی",
  "food-mill": "عصردانه غذاساز خردکن آسیاب",
  "for-sale": "حراج رایگان اهدا",
  "furniture": "مبل مبلمان مبل تک نفره مبل استیل راحتی کاناپه",
  "game-consoles-and-video-games": "پلی استیشن ps5 ps4 ایکس باکس نینتندو بازی کنسول",
  "garden-and-landscaping": "باغبانی هرس درخت فضای سبز محوطه سازی نهال",
  "gift-certificate": "کارت هدیه",
  "guitar-bass-amplifier": "گیتار بیس آمپلی فایر",
  "health-beauty": "عطر ادکلن آرایشی بهداشتی لوازم آرایش",
  "heavy": "کامیون نیسان کشنده باری سنگین",
  "historical": "کتاب تاریخی",
  "historical-objects": "عتیقه کلکسی",
  "home-catering": "ظروف پذیرایی",
  "horses-equestrian": "اسب سواری",
  "house-villa-rent": "اجاره خانه ویلا حیاط",
  "house-villa-sell": "فروش خانه ویلا حیاط",
  "industrial-machinery": "دستگاه صنعتی تراش cnc پرس",
  "industrial-technology": "استخدام تکنسین فنی صنعتی",
  "industry-agriculture-business-rent": "اجاره سوله کارخانه زمین کشاورزی انبار",
  "industry-agriculture-business-sell": "فروش سوله کارخانه زمین کشاورزی انبار",
  "janitorial-cleaning": "استخدام نظافتچی نیروی خدماتی سرایدار",
  "jewelry": "طلا جواهر",
  "juicers": "آبمیوه گیری مرکبات گیر",
  "lamps": "لامپ",
  "lampshade": "آباژور چراغ خواب",
  "laptops": "لپ تاپ لب تاب لپ تاپ نوتبوک مک بوک کامپیوتر همراه",
  "leisure-hobbies-toys": "اسباب بازی",
  "light": "ماشین خودرو سواری پژو پراید دنا سمند تیبا وانت",
  "literary": "کتاب رمان",
  "lost-animals": "حیوان گمشده پیدا شده",
  "lost-things": "اشیاء گمشده پیدا شده مدارک",
  "lumbar-pillow": "پشتی",
  "magazines": "مجله نشریه",
  "mat": "پادری",
  "mattress": "تشک",
  "media-advertising": "استخدام گرافیست رسانه تیزر",
  "medical-equipment": "تجهیزات پزشکی ویلچر",
  "mirror": "آینه قدی",
  "mobile-phones": "گوشی موبایل آیفون سامسونگ شیائومی تلفن همراه",
  "mobile-tablet-accessories": "قاب شارژر هندزفری هدفون لوازم جانبی گوشی",
  "modem-and-network-equipment": "مودم روتر تقویت اینترنت",
  "moquette": "موکت",
  "motorcycles": "موتور موتورسیکلت اسکوتر برقی",
  "movies-and-music": "فیلم موسیقی cd",
  "mp3-player": "هدفون مپ پخش آهنگ",
  "natural-plants": "گل گیاه آپارتمانی",
  "office-decoration": "میز اداری صندلی اداری مبلمان اداری",
  "office-rent": "اجاره دفتر اتاق اداری مطب",
  "office-sell": "فروش دفتر اتاق اداری مطب",
  "offices": "تجهیزات اداری",
  "other-appliances": "لوازم برقی",
  "oven-baking-appliances": "اجاق گاز فر توستر اجاق برقی",
  "paintings-picture": "تابلو نقاشی",
  "partnership": "مشارکت در ساخت",
  "parts-accessories": "لوازم یدکی قطعات خودرو",
  "parts-and-accessories": "رم هارد ssd پردازنده مادربرد کارت گرافیک قطعات کامپیوتر",
  "personal-toys": "اسباب بازی بچه",
  "phone": "تلفن رومیزی بی سیم",
  "phone-desk": "میز تلفن",
  "piano-keyboard": "پیانو کیبورد ارگ",
  "pictorial-carpet": "تابلو فرش",
  "plot-old": "زمین کلنگی",
  "pot-kettle": "قوری کتری",
  "presell": "پیش فروش",
  "printer-scaner-copier": "پرینتر چاپگر اسکنر دستگاه کپی فکس",
  "range-hood": "هود",
  "refrigerator-freezer": "یخچال فریزر ساید بای ساید",
  "religious": "کتاب مذهبی قرآن",
  "rental": "اجاره خودرو رنتال",
  "reptile": "خزنده مارمار",
  "research": "پرسشنامه تحقیق",
  "rhinestones": "بدلیجات نقره",
  "ride-sharing": "هم مسیر سواری اشتراکی",
  "rodents-rabbits": "همستر خرگوش",
  "rubber-carpet": "روفرشی",
  "rugs-woolen-cloth": "گلیم جاجیم گبه",
  "sales-marketing": "استخدام فروشنده بازاریاب",
  "sewing-accessories": "خیه بافتنی",
  "sewing-machine": "چرخ خیاطی",
  "shoe-rack-drawer": "کمد دراور جاکفشی کمد لباس",
  "shoes-belt-bag": "کیف کفش کفش مردانه کیف دوشی کمربند",
  "shop-and-cash": "تجهیزات مغازه صندوق",
  "shop-rent": "اجاره مغازه حجره غرفه پاساژ",
  "shop-restaurant": "استخدام گارسون آشپز کافه رستوران",
  "shop-sell": "فروش مغازه حجره غرفه",
  "sim-card": "سیم کارت کد یکبار مصرف",
  "sport": " لوازم ورزشی",
  "stationery": "لوازم التحریر",
  "steam-iron": "اتو بخار",
  "stereo-surround": "بانک صوتی اسپیکر باند",
  "stoves-heaters-fireplaces": "بخاری هیتر شومینه",
  "strollers-and-accessories": "کالسکه",
  "suite-apartment": "سوئیت",
  "tablecloths": "سفره حوله",
  "tablet": "تبلت آیپد",
  "teaching": "تدریس خصوصی زبان کنکور ریاضی فیزیک آموزش موسیقی کلاس معلم تدریس آنلاین",
  "theatre-and-cinema": "تئاتر سینما بلیت",
  "toolbox": "ابزار دریل جوش ابزار برقی",
  "traditional": "تار سه تار کمانچه ساز سنتی",
  "training": "هالتر دمبل بدنسازی",
  "transport": "باربری اسباب کشی پیک موتور پیک وانت بار خاور سرویس مسافر جابه جایی",
  "transportation": "استخدام راننده",
  "travel-packages": "تور مسافرت پرواز چارتر هتل اقامتگاه بوم گردی",
  "tv-projector": "تلویزیون ال ای دی اسکرین پروژکتور ویدئو پروژکتور",
  "tv-stand": "میز تلویزیون",
  "vacuums-cleaner": "جاروبرقی جارو شارژی بخارشو",
  "villa": "ویلا باغ استخر شمال شمال روستایی",
  "violins": "ویولن",
  "wall-clock": "ساعت دیواری",
  "washing-machines": "لباسشویی ماشین لباسشویی خشک کن",
  "watches": "ساعت مچی",
  "water-cooler": "کولر آبی",
  "water-cooler-refinery": "آبسردکن تصفیه آب",
  "water-heater-package-radiator": "آبگرمکن پکیج شوفاژ",
  "wc-accessories": "سرویس بهداشتی",
  "wind": "کلارینت فلوت نی ساز بادی",
  "winter-sports": "اسکی برف",
  "workspace": "دفتر کار فضای آموزشی",
};

/** Ranked, not merely filtered: «تعمیر لپ» must put رایانه‌ای و موبایل above رایانه همراه. */
function wordScore(word: string, list: string[]): number {
  let best = 0;
  for (const token of list) {
    if (token === word) return 4;
    if (token.startsWith(word) && best < 3) best = 3;
  }
  return best;
}

function rankLeaves(query: string, leaves: Leaf[], limit = 60): Leaf[] {
  const words = tokens(query).filter((w) => w.length > 1);
  if (!words.length) return leaves.slice(0, limit);
  const phrase = squash(query);
  const hits = leaves
    .map((l) => {
      const path = tokens(`${l.path || ""} ${l.name}`);
      const alias = tokens(CATEGORY_WORDS[l.slug] || "");
      let score = 0;
      for (const w of words) {
        const inPath = wordScore(w, path);
        score += inPath ? inPath * 3 : wordScore(w, alias) * 2;
      }
      if (phrase.length > 2 && (squash(l.path).includes(phrase) || squash(CATEGORY_WORDS[l.slug] || "").includes(phrase))) {
        score += 5;
      }
      return { l, score };
    })
    .filter((h) => h.score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, limit);
  return hits.map((h) => h.l);
}

export default function DivarPage() {
  const router = useRouter();
  const toast = useToast();
  const { busy, run } = useMutation();

  const [tab, setTab] = useState<"ads" | "new" | "wallet">("ads");
  const [rows, setRows] = useState<DivarAd[]>([]);
  const [accounts, setAccounts] = useState<ChannelAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<FilterId>("all");
  const [accountFilter, setAccountFilter] = useState("");
  const [query, setQuery] = useState("");
  const [menuAd, setMenuAd] = useState<DivarAd | null>(null);
  const [publishAd, setPublishAd] = useState<DivarAd | null>(null);
  const [payAd, setPayAd] = useState<DivarAd | null>(null);
  const [editing, setEditing] = useState<DivarAd | null>(null);

  // Catalog reads are public on Divar's side and cached a day by the API; fetch them once, lazily.
  const [cities, setCities] = useState<City[]>([]);
  const [leaves, setLeaves] = useState<Leaf[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [wallet, setWallet] = useState<WalletRow[]>([]);

  const accountName = useMemo(() => {
    const map: Record<string, string> = {};
    for (const a of accounts) map[a.id] = a.label || a.external_id || a.phone || a.id.slice(0, 8);
    return map;
  }, [accounts]);

  const cityName = useMemo(() => {
    const map: Record<number, string> = {};
    for (const c of cities) map[c.id] = c.name;
    return map;
  }, [cities]);

  const categoryName = useMemo(() => {
    const map: Record<string, string> = {};
    for (const l of leaves) map[l.slug] = l.name;
    return map;
  }, [leaves]);

  async function loadAds(silent = false) {
    try {
      setRows(await api<DivarAd[]>("/divar/ads?limit=100"));
    } catch (e) {
      if (!silent) toast.push(e instanceof Error ? e.message : "خطا", "err");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void Promise.all([
      loadAds(),
      api<ChannelAccount[]>("/channels/accounts?channel=divar").catch(() => [] as ChannelAccount[]),
      api<WalletRow[]>("/divar/wallet").catch(() => [] as WalletRow[])
    ])
      .then(([, accs, w]) => {
        setAccounts(accs || []);
        setWallet(w || []);
      })
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    void ensureCatalog();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const needsPoll = rows.some((r) => POLLING.has(r.status));
  useEffect(() => {
    if (!needsPoll) return;
    const id = window.setInterval(() => void loadAds(true), POLL_MS);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsPoll]);

  useEffect(() => {
    if (tab === "wallet") void refreshWallet();
    if (tab !== "ads") setMenuAd(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  async function refreshWallet() {
    const w = await run(() => api<WalletRow[]>("/divar/wallet").catch(() => null));
    if (w) setWallet(w);
  }

  async function ensureCatalog() {
    if (cities.length || catalogLoading) return;
    setCatalogLoading(true);
    try {
      const [c, l] = await Promise.all([
        api<City[]>("/divar/catalog/cities"),
        api<Leaf[]>("/divar/catalog/categories")
      ]);
      setCities(c || []);
      setLeaves(l || []);
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "کاتالوگ دیوار نرسید", "err");
    } finally {
      setCatalogLoading(false);
    }
  }

  useEffect(() => {
    if (tab === "new") void ensureCatalog();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  function startNew() {
    setEditing(null);
    setTab("new");
  }

  function editAd(ad: DivarAd) {
    setEditing(ad);
    setTab("new");
    setMenuAd(null);
  }

  const counts = useMemo(() => {
    const base: Record<FilterId, number> = { all: rows.length, live: 0, flight: 0, payment: 0, problem: 0, rest: 0 };
    for (const r of rows) base[statusGroup(r.status)] += 1;
    return base;
  }, [rows]);

  const owed = useMemo(
    () => rows.filter((r) => r.status === "awaiting_payment").reduce((sum, r) => sum + (r.tariff_amount || 0), 0),
    [rows]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((r) => {
      if (accountFilter && r.account_id !== accountFilter) return false;
      if (statusFilter !== "all" && statusGroup(r.status) !== statusFilter) return false;
      if (!q) return true;
      const hay = [
        r.title,
        r.description,
        accountName[r.account_id] || "",
        cityName[r.city_id] || "",
        categoryName[r.category] || r.category,
        r.divar_state
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [rows, accountFilter, statusFilter, query, accountName, cityName, categoryName]);

  async function act(ad: DivarAd, verb: "refresh" | "cancel") {
    setMenuAd(null);
    const out = await run(() => api<DivarAd>(`/divar/ads/${ad.id}/${verb}`, { method: "POST" }));
    if (out) {
      toast.push(verb === "refresh" ? "بازخوانی از دیوار در صف کانکتور افتاد" : "آگهی لغو شد", "ok");
      void loadAds(true);
    }
  }

  async function copyLink(ad: DivarAd) {
    setMenuAd(null);
    if (!ad.ad_url) return;
    try {
      await navigator.clipboard.writeText(ad.ad_url);
      toast.push("لینک آگهی کپی شد", "ok");
    } catch {
      toast.push("کپی در این مرورگر مجاز نیست", "err");
    }
  }

  async function onSaved(ad: DivarAd) {
    setEditing(null);
    setTab("ads");
    await loadAds(true);
    toast.push(
      ad.status === "needs_input" ? "پاسخ‌ها ثبت شد؛ کانکتور ادامه می‌دهد" : "آگهی ذخیره و برای کانکتور صف شد",
      "ok"
    );
  }

  function rowItems(ad: DivarAd): ActionSheetItem[] {
    const editable = ["queued", "failed", "needs_input", "awaiting_confirm"].includes(ad.status);
    return [
      ...(editable
        ? [{ id: "edit", label: ad.needs?.length ? "پاسخ به پرسش‌های دیوار" : "ویرایش", onSelect: () => editAd(ad) }]
        : []),
      ...(ad.status === "awaiting_confirm"
        ? [{ id: "publish", label: "ارسال به دیوار", tone: "accent" as const, onSelect: () => { setMenuAd(null); setPublishAd(ad); } }]
        : []),
      ...(ad.status === "awaiting_payment"
        ? [{ id: "pay", label: "پرداخت و انتشار", tone: "accent" as const, onSelect: () => { setMenuAd(null); setPayAd(ad); } }]
        : []),
      ...(ad.post_token || ad.manage_token
        ? [{ id: "refresh", label: "بازخوانی وضعیت از دیوار", onSelect: () => void act(ad, "refresh") }]
        : []),
      ...(ad.ad_url
        ? [
            { id: "open", label: "باز کردن آگهی", href: ad.ad_url },
            { id: "copy", label: "کپی لینک", onSelect: () => void copyLink(ad) }
          ]
        : []),
      ...(!["published", "publishing", "paying", "cancelled"].includes(ad.status)
        ? [{ id: "cancel", label: "لغو آگهی", tone: "danger" as const, onSelect: () => void act(ad, "cancel") }]
        : [])
    ];
  }

  return (
    <Shell
      title="دیوار"
      sub="مدیریت آگهی‌ها، ثبت آگهی جدید و کیف‌پول شماره‌ها"
      search={tab === "ads" ? query : ""}
      onSearch={setQuery}
      actions={
        <Button size="sm" onClick={startNew} aria-label="آگهی جدید">
          <IconPlus size={18} />
          <span className="divar-new-label">آگهی جدید</span>
        </Button>
      }
    >
      {loading ? (
        <PageLoading />
      ) : (
        <div className="divar-page">
          <div className="divar-tabs" role="tablist" aria-label="بخش‌های دیوار">
            {(
              [
                { id: "ads", label: "آگهی‌ها", count: rows.length },
                { id: "new", label: "ثبت آگهی", count: 0 },
                { id: "wallet", label: "شماره‌ها و کیف‌پول", count: accounts.length }
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                className={`divar-tab${tab === t.id ? " active" : ""}`}
                onClick={() => setTab(t.id)}
              >
                {t.label}
                {t.count ? <span className="count">{faNum(t.count)}</span> : null}
              </button>
            ))}
          </div>

          {tab === "ads" ? (
            accounts.length === 0 ? (
              <Card>
                <EmptyState
                  title="شمارۀ دیواری وصل نیست"
                  text="برای ثبت آگهی اول یک شمارهٔ دیوار را در کانال‌ها وصل کنید (کد تأیید با همان خط)."
                  action={<Button onClick={() => router.push("/channels")}>برو به کانال‌ها</Button>}
                />
              </Card>
            ) : (
              <>
                <div className="divar-overview">
                  <div className="divar-kpi">
                    <span>آگهی‌ها</span>
                    <strong>{faNum(rows.length)}</strong>
                  </div>
                  <div className="divar-kpi accent">
                    <span>در جریان</span>
                    <strong>{faNum(counts.flight)}</strong>
                  </div>
                  <div className="divar-kpi danger">
                    <span>منتظر پرداخت</span>
                    <strong>{faNum(counts.payment)}</strong>
                  </div>
                  <div className="divar-kpi">
                    <span>بدهی</span>
                    <strong>{owed > 0 ? toman(owed) : faNum(0)}</strong>
                  </div>
                  <div className="divar-kpi success">
                    <span>منتشر شده</span>
                    <strong>{faNum(counts.live)}</strong>
                  </div>
                </div>

                <div className="divar-toolbar">
                  <div className="divar-filter" role="tablist" aria-label="فیلتر وضعیت">
                    {FILTERS.map((f) => (
                      <button
                        key={f.id}
                        type="button"
                        role="tab"
                        aria-selected={statusFilter === f.id}
                        className={`divar-filter-chip${statusFilter === f.id ? " active" : ""}`}
                        onClick={() => setStatusFilter(f.id)}
                      >
                        {f.label}
                        <span className="count">{faNum(counts[f.id])}</span>
                      </button>
                    ))}
                  </div>
                  <div className="divar-toolbar-trail">
                    <SearchSelect
                      value={accountFilter}
                      onChange={(v) => setAccountFilter(v)}
                      ariaLabel="فیلتر شماره"
                      placeholder="همهٔ شماره‌ها"
                      size="sm"
                    >
                      <option value="">همهٔ شماره‌ها</option>
                      {accounts.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.label || a.external_id || a.phone || a.id.slice(0, 8)}
                        </option>
                      ))}
                    </SearchSelect>
                    <span className="divar-result-count">
                      {faNum(filtered.length)} از {faNum(rows.length)} آگهی
                    </span>
                  </div>
                </div>

                {rows.length === 0 ? (
                  <Card>
                    <EmptyState
                      title="هنوز آگهی‌ای ثبت نکرده‌اید"
                      text="یک آگهی بسازید؛ ثبت آن روی دیوار رایگان است و پول فقط وقتی کسر می‌شود که «پرداخت و انتشار» را بزنید."
                      action={
                        <Button onClick={startNew}>
                          <IconPlus size={18} />
                          آگهی جدید
                        </Button>
                      }
                    />
                  </Card>
                ) : filtered.length === 0 ? (
                  <Card>
                    <EmptyState
                      title="آگهی‌ای با این فیلتر پیدا نشد"
                      text="فیلتر وضعیت، شماره یا عبارت جستجو را تغییر دهید."
                      action={
                        <Button
                          variant="secondary"
                          onClick={() => {
                            setStatusFilter("all");
                            setAccountFilter("");
                            setQuery("");
                          }}
                        >
                          پاک کردن فیلترها
                        </Button>
                      }
                    />
                  </Card>
                ) : (
                  <div className="divar-list">
                    {filtered.map((ad) => {
                      const needs = ad.needs || [];
                      return (
                        <article key={ad.id} className={`divar-ad-card is-${ad.status}`}>
                          <div className="divar-ad-head">
                            <div className="divar-ad-head-main">
                              <h3 className="divar-ad-title">{ad.title || "بدون عنوان"}</h3>
                              <span className="divar-ad-account">
                                <i className="fa-solid fa-mobile-screen" aria-hidden />
                                {accountName[ad.account_id] || "شمارۀ حذف‌شده"}
                              </span>
                              {ad.divar_state ? (
                                <span className="divar-ad-state">
                                  دیوار: {ad.divar_state}
                                  {ad.state_checked_at ? ` · ${stamp(ad.state_checked_at)}` : ""}
                                </span>
                              ) : null}
                            </div>
                            <div className="divar-ad-head-trail">
                              <Badge tone={STATUS_TONE[ad.status] || "default"}>
                                {STATUS_FA[ad.status] || ad.status}
                              </Badge>
                              <Button
                                className="divar-more-btn"
                                variant="secondary"
                                size="sm"
                                aria-label="عملیات آگهی"
                                onClick={() => setMenuAd(ad)}
                              >
                                ⋯
                              </Button>
                            </div>
                          </div>

                          <div className="divar-ad-meta">
                            {ad.category ? (
                              <span title={ad.category}>
                                <i className="fa-solid fa-tag" aria-hidden />
                                {categoryName[ad.category] || ad.category}
                              </span>
                            ) : null}
                            {ad.city_id ? (
                              <span>
                                <i className="fa-solid fa-location-dot" aria-hidden />
                                {cityName[ad.city_id] || `شهر ${faNum(ad.city_id)}`}
                              </span>
                            ) : null}
                            {ad.price ? (
                              <span>
                                <i className="fa-solid fa-price-tag" aria-hidden />
                                قیمت آگهی: {toman(ad.price)}
                              </span>
                            ) : null}
                            {ad.photos?.length ? (
                              <span>
                                <i className="fa-solid fa-image" aria-hidden />
                                {faNum(ad.photos.length)} تصویر
                              </span>
                            ) : null}
                          </div>

                          {ad.step_label ? (
                            <div className="divar-ad-step">
                              {ad.step_label}
                              {ad.page ? ` · برگهٔ ${faNum(ad.page)}` : ""}
                            </div>
                          ) : null}

                          {needs.length ? (
                            <div className="divar-ad-needs">
                              <span>دیوار برای این دسته سؤال دارد:</span>
                              <ul>
                                {needs.slice(0, 4).map((n) => (
                                  <li key={n.key}>{n.title || n.key}</li>
                                ))}
                              </ul>
                              <Button size="sm" onClick={() => editAd(ad)}>
                                پاسخ به پرسش‌ها
                              </Button>
                            </div>
                          ) : null}

                          {ad.blockers?.length ? (
                            <ul className="divar-ad-blockers">
                              {ad.blockers.slice(0, 4).map((b, i) => (
                                <li key={i}>{b}</li>
                              ))}
                            </ul>
                          ) : null}

                          {ad.tariff_amount || ad.paid_toman ? (
                            <div className="divar-ad-money">
                              {ad.tariff_amount ? (
                                <div className="divar-money-chip">
                                  <span>تعرفهٔ دیوار</span>
                                  <strong>{toman(ad.tariff_amount)}</strong>
                                </div>
                              ) : null}
                              {ad.paid_toman ? (
                                <div className="divar-money-chip ok">
                                  <span>پرداخت‌شده</span>
                                  <strong>{toman(ad.paid_toman)}</strong>
                                  {ad.paid_at ? <em>{stamp(ad.paid_at)}</em> : null}
                                </div>
                              ) : null}
                              {ad.status === "awaiting_payment" ? (
                                <Button size="sm" onClick={() => setPayAd(ad)}>
                                  پرداخت و انتشار
                                </Button>
                              ) : null}
                            </div>
                          ) : null}

                          {ad.ad_url ? (
                            <div className="divar-ad-link">
                              <a href={ad.ad_url} target="_blank" rel="noreferrer">
                                {ad.ad_url}
                              </a>
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => {
                                  void copyLink(ad);
                                }}
                              >
                                کپی
                              </Button>
                            </div>
                          ) : null}

                          {ad.error ? <p className="divar-ad-error">{ad.error}</p> : null}

                          {ad.status === "awaiting_confirm" ? (
                            <div className="divar-ad-actions">
                              <Button size="sm" onClick={() => setPublishAd(ad)}>
                                ارسال به دیوار
                              </Button>
                              <span className="divar-ad-hint">هنوز پولی کسر نمی‌شود</span>
                            </div>
                          ) : null}
                        </article>
                      );
                    })}
                  </div>
                )}
              </>
            )
          ) : null}

          {tab === "new" ? (
            <AdForm
              key={editing?.id || "new"}
              accounts={accounts}
              cities={cities}
              leaves={leaves}
              catalogLoading={catalogLoading}
              initial={editing}
              busy={busy}
              onSubmit={async (payload) => {
                const out = await run(() =>
                  editing
                    ? api<DivarAd>(`/divar/ads/${editing.id}`, {
                        method: "PATCH",
                        body: JSON.stringify(payload.patch)
                      })
                    : api<DivarAd>("/divar/ads", { method: "POST", body: JSON.stringify(payload.create) })
                );
                if (out) await onSaved(out);
              }}
              onCancel={() => {
                setEditing(null);
                setTab("ads");
              }}
            />
          ) : null}

          {tab === "wallet" ? (
            <div className="divar-wallet">
              <div className="divar-wallet-note">
                موجودی هر شماره را کانکتوری می‌خواند که آن خط روی آن جفت شده است — روی سرور هر ۱۵ دقیقه یک‌بار.
                شمارۀ روی لپ‌تاپ مشتری تا فاز ادج برای ما قابل خواندن نیست.
              </div>
              {accounts.length === 0 ? (
                <Card>
                  <EmptyState
                    title="شمارۀ دیواری ثبت نشده"
                    text="از بخش کانال‌ها یک خط دیوار وصل کنید تا کیف‌پولش این‌جا دیده شود."
                    action={<Button onClick={() => router.push("/channels")}>برو به کانال‌ها</Button>}
                  />
                </Card>
              ) : (
                <>
                  <div className="divar-wallet-head">
                    <h3>شماره‌ها</h3>
                    <Button size="sm" variant="secondary" loading={busy} onClick={() => void refreshWallet()}>
                      تازه‌سازی
                    </Button>
                  </div>
                  {wallet.length === 0 ? (
                    <Card>
                      <EmptyState
                        title="هنوز خواندی از دیوار نرسیده"
                        text="کانکتور باید نشست آن شماره را زنده داشته باشد؛ اگر تازه وصل کرده‌اید، چند دقیقه صبر کنید."
                      />
                    </Card>
                  ) : (
                    <div className="divar-wallet-grid">
                      {wallet.map((w) => (
                        <article key={w.account_id} className="divar-wallet-card">
                          <div className="divar-wallet-card-head">
                            <strong>{w.label || w.phone || w.account_id.slice(0, 8)}</strong>
                            <Badge tone={w.online ? "online" : "offline"}>{w.online ? "آنلاین" : "آفلاین"}</Badge>
                          </div>
                          <div className="divar-wallet-phone">{w.phone || "—"}</div>
                          <div className="divar-wallet-balance">
                            {w.hosting === "edge" ? (
                              <span className="is-unknown">قابل خواندن نیست</span>
                            ) : w.wallet_checked_at ? (
                              toman(w.wallet_toman)
                            ) : (
                              <span className="is-unknown">هنوز خوانده نشده</span>
                            )}
                            {w.wallet_checked_at && w.hosting !== "edge" ? (
                              <em>{stamp(w.wallet_checked_at)}</em>
                            ) : null}
                          </div>
                          <div className="divar-wallet-facts">
                            <span>
                              منتشر شده: <strong>{faNum(w.ads_live)}</strong>
                            </span>
                            <span>
                              منتظر پرداخت: <strong>{faNum(w.ads_awaiting_payment)}</strong>
                            </span>
                            {w.owed_toman > 0 ? (
                              <span className="is-owed">بدهی: {toman(w.owed_toman)}</span>
                            ) : null}
                          </div>
                          <div className="divar-wallet-tags">
                            <Badge tone={w.hosting === "edge" ? "accent" : "default"}>
                              {w.hosting === "edge" ? "روی لپ‌تاپ مشتری" : "روی سرور"}
                            </Badge>
                            <span className="divar-wallet-pairing">{w.pairing_state || "disconnected"}</span>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
          ) : null}
        </div>
      )}

      <ActionSheet
        open={!!menuAd}
        title={menuAd?.title || "آگهی"}
        onClose={() => setMenuAd(null)}
        items={menuAd ? rowItems(menuAd) : []}
      />

      <PublishModal
        ad={publishAd}
        busy={busy}
        accountLabel={publishAd ? accountName[publishAd.account_id] || "" : ""}
        cityName={publishAd ? cityName[publishAd.city_id] || "" : ""}
        onClose={() => setPublishAd(null)}
        onConfirm={async (ad) => {
          const out = await run(() =>
            api<DivarAd>(`/divar/ads/${ad.id}/publish`, {
              method: "POST",
              body: JSON.stringify({ tariff_amount: ad.tariff_amount, confirm: true })
            })
          );
          if (out) {
            setPublishAd(null);
            toast.push("آگهی به دیوار رفت؛ نتیجه در همین لیست تازه می‌شود", "ok");
            await loadAds(true);
          }
        }}
      />

      <PayModal
        ad={payAd}
        busy={busy}
        wallet={payAd ? wallet.find((w) => w.account_id === payAd.account_id) || null : null}
        onClose={() => setPayAd(null)}
        onConfirm={async (ad, amount) => {
          const out = await run(() =>
            api<DivarAd>(`/divar/ads/${ad.id}/pay`, {
              method: "POST",
              body: JSON.stringify({
                cost_ids: (ad.cost_ids || []).map((c) => Number(c)),
                tariff_amount: amount,
                confirm: true
              })
            })
          );
          if (out) {
            setPayAd(null);
            toast.push("پرداخت انجام شد", "ok");
            await loadAds(true);
            const w = await run(() => api<WalletRow[]>("/divar/wallet").catch(() => null));
            if (w) setWallet(w);
          }
        }}
      />
    </Shell>
  );
}

/* ------------------------------------------------------------------ ثبت آگهی */

function AdForm({
  accounts,
  cities,
  leaves,
  catalogLoading,
  initial,
  busy,
  onSubmit,
  onCancel
}: {
  accounts: ChannelAccount[];
  cities: City[];
  leaves: Leaf[];
  catalogLoading: boolean;
  initial: DivarAd | null;
  busy: boolean;
  onSubmit: (payload: { create: Record<string, unknown>; patch: Record<string, unknown> }) => Promise<void>;
  onCancel: () => void;
}) {
  const toast = useToast();
  const [accountId, setAccountId] = useState(initial?.account_id || accounts[0]?.id || "");
  const [title, setTitle] = useState(initial?.title || "");
  const [description, setDescription] = useState(initial?.description || "");
  const [photos, setPhotos] = useState<(string | { path?: string })[]>(initial?.photos || []);
  const [category, setCategory] = useState(initial?.category || "");
  const [cityId, setCityId] = useState(String(initial?.city_id || ""));
  const [districtId, setDistrictId] = useState(String(initial?.district_id || ""));
  const [districts, setDistricts] = useState<District[]>([]);
  const [price, setPrice] = useState(String(initial?.price || ""));
  const [callEnabled, setCallEnabled] = useState(initial?.contact?.call_enabled !== false);
  const [chatEnabled, setChatEnabled] = useState(initial?.contact?.chat_enabled !== false);
  const [answers, setAnswers] = useState<Record<string, unknown>>(
    () => ({ ...(initial?.attributes || {}) }) as Record<string, unknown>
  );
  const [saving, setSaving] = useState(false);
  const [cityHits, setCityHits] = useState<City[] | null>(null);
  const [citySearching, setCitySearching] = useState(false);
  const [catQuery, setCatQuery] = useState("");
  const cityTimer = useRef(0);
  const answersFor = useRef(initial?.category || "");

  const city = cities.find((c) => String(c.id) === cityId) || null;
  const cityChoices = cityHits?.length
    ? cityHits
    : withSelected(cities, (c) => String(c.id) === cityId, 60);
  const catChoices = catQuery.trim()
    ? rankLeaves(catQuery, leaves)
    : withSelected(leaves, (l) => l.slug === category, 60);

  /** Attributes are a category's schema, known only from that category's step-2 render. Carrying
   *  «متراژ» into a services ad is how the same walk gets rejected twice, so the answers go with it. */
  function pickCategory(next: string) {
    setCategory(next);
    if (next === answersFor.current) return;
    answersFor.current = next;
    setAnswers((cur) => {
      if (!Object.keys(cur).length) return cur;
      toast.push("ویژگی‌های دستهٔ قبل پاک شد — دیوار ویژگی‌های این دسته را می‌پرسد", "info");
      return {};
    });
  }

  function searchCities(q: string) {
    const needle = q.trim();
    window.clearTimeout(cityTimer.current);
    if (!needle) {
      setCityHits(null);
      return;
    }
    cityTimer.current = window.setTimeout(() => {
      setCitySearching(true);
      void api<City[]>(`/divar/catalog/cities?q=${encodeURIComponent(needle)}`)
        .then((rows) => setCityHits(rows.slice(0, 60)))
        .catch(() => setCityHits(null))
        .finally(() => setCitySearching(false));
    }, 250);
  }
  const needs = initial?.needs || [];

  useEffect(() => {
    if (!cityId) {
      setDistricts([]);
      setDistrictId("");
      return;
    }
    let alive = true;
    void api<District[]>(`/divar/catalog/districts?city_id=${encodeURIComponent(cityId)}`)
      .then((d) => {
        if (alive) setDistricts(d || []);
      })
      .catch(() => {
        if (alive) setDistricts([]);
      });
    return () => {
      alive = false;
    };
  }, [cityId]);

  async function addFiles(files: FileList | null) {
    if (!files?.length) return;
    const room = MAX_PHOTOS - photos.length;
    if (room <= 0) {
      toast.push(`دیوار بیشتر از ${faNum(MAX_PHOTOS)} تصویر نمی‌گیرد`, "err");
      return;
    }
    const picked = Array.from(files).slice(0, room);
    try {
      const urls = await Promise.all(picked.map(fileToDataUrl));
      setPhotos((cur) => [...cur, ...urls.filter(Boolean)].slice(0, MAX_PHOTOS));
    } catch (e) {
      toast.push(e instanceof Error ? e.message : "تصویر خوانده نشد", "err");
    }
  }

  function submit() {
    const body = {
      title: title.trim(),
      description: description.trim(),
      category,
      price: Math.max(0, Number(asciiDigits(price) || 0)),
      city_id: Number(cityId || 0),
      district_id: Number(districtId || 0),
      latitude: city?.latitude || initial?.latitude || 0,
      longitude: city?.longitude || initial?.longitude || 0,
      attributes: answers,
      photos
    };
    const clean = {
      ...body,
      account_id: accountId,
      call_enabled: callEnabled,
      chat_enabled: chatEnabled
    };
    if (!accountId) {
      toast.push("اول یک شمارهٔ دیوار وصل کنید", "err");
      return;
    }
    if (clean.title.length < 3) {
      toast.push("عنوان آگهی کوتاه است", "err");
      return;
    }
    if (!clean.description) {
      toast.push("متن آگهی را بنویسید", "err");
      return;
    }
    if (!clean.category) {
      toast.push("دستهٔ آگهی را انتخاب کنید", "err");
      return;
    }
    if (!clean.city_id) {
      toast.push("شهر آگهی را انتخاب کنید", "err");
      return;
    }
    for (const n of needs) {
      if (!n.required) continue;
      const v = answers[n.key];
      const empty = v === undefined || v === "" || v === null || (Array.isArray(v) && v.length === 0);
      if (empty) {
        toast.push(`«${n.title || n.key}» را جواب دهید`, "err");
        return;
      }
    }
    setSaving(true);
    void onSubmit({
      create: clean,
      patch: { ...body, contact: { call_enabled: callEnabled, chat_enabled: chatEnabled } }
    }).finally(() => setSaving(false));
  }

  const locked = !!initial && !["queued", "failed", "needs_input", "awaiting_confirm"].includes(initial.status);

  return (
    <div className="divar-form">
      <Card>
        <div className="divar-form-head">
          <div>
            <h3>{initial ? (needs.length ? "پاسخ به پرسش‌های دیوار" : "ویرایش آگهی") : "آگهی جدید دیوار"}</h3>
            <p>
              {initial
                ? "هر مقدار این‌جا عوض شود، آگهی از اول به کانکتور می‌رود؛ محوالهٔ قبلی دیوار دیگر به درد نمی‌خورد."
                : "این فرم فقط «قصد» شما را ذخیره می‌کند. ارسال به دیوار و پرداخت هر دو جای دیگری تأیید می‌شوند."}
            </p>
          </div>
          {locked ? <Badge tone="accent">در دست کانکتور — فعلاً فقط بازخوانی</Badge> : null}
        </div>

        {initial && !needs.length ? (
          <EmptyState
            title="ویرایش این آگهی ممکن نیست"
            text="وضعیتش اجازهٔ تغییر نمی‌دهد. اگر روی دیوار منتشر شده، فقط می‌توانید وضعیتش را بازخوانی کنید."
            action={
              <Button variant="secondary" onClick={onCancel}>
                بازگشت به لیست
              </Button>
            }
          />
        ) : (
          <>
            <section className="campaign-form-section">
              <div className="campaign-form-head">
                <span className="campaign-form-step" aria-hidden>
                  ۱
                </span>
                <div className="campaign-form-head-copy">
                  <h4>متن و تصاویر</h4>
                  <p>عنوان حداکثر ۲۰۰ نویسه؛ دیوار روی طول و تکرار متن حساس است و ایرادش را برگهٔ بعد می‌گوید.</p>
                </div>
              </div>
              <div className="form-grid">
                <label>
                  <span>شمارۀ دیوار</span>
                  <SearchSelect value={accountId} onChange={setAccountId} ariaLabel="شمارۀ دیوار">
                    {accounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.label || a.external_id || a.phone || a.id.slice(0, 8)}
                      </option>
                    ))}
                  </SearchSelect>
                </label>
                <label>
                  <span>عنوان آگهی</span>
                  <input
                    value={title}
                    maxLength={200}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="مثلاً تعمیر لپ‌تاپ در بانه"
                  />
                </label>
                <label className="full">
                  <span>توضیحات</span>
                  <textarea rows={6} value={description} onChange={(e) => setDescription(e.target.value)} />
                </label>
                <div className="full divar-photos">
                  <span className="divar-photos-label">تصاویر ({faNum(photos.length)}/{faNum(MAX_PHOTOS)})</span>
                  <div className="divar-photo-row">
                    {photos.map((p, i) => (
                      <div className="divar-photo" key={`${i}-${typeof p === "string" ? p.slice(0, 18) : p.path}`}>
                        {typeof p === "string" ? (
                          <img src={p} alt="" />
                        ) : (
                          <span className="divar-photo-token">
                            <i className="fa-solid fa-image" aria-hidden />
                            آپلودشده
                          </span>
                        )}
                        <button
                          type="button"
                          aria-label="حذف تصویر"
                          onClick={() => setPhotos((cur) => cur.filter((_, j) => j !== i))}
                        >
                          ×
                        </button>
                      </div>
                    ))}
                    {photos.length < MAX_PHOTOS ? (
                      <label className="divar-photo-add">
                        <input type="file" accept="image/*" multiple onChange={(e) => void addFiles(e.target.files)} />
                        <i className="fa-solid fa-plus" aria-hidden />
                        <span>افزودن</span>
                      </label>
                    ) : null}
                  </div>
                  <p className="divar-hint">
                    تصویر در همین مرورگر کوچک و به دیوار آپلود می‌شود؛ اگر آگهی را بعداً ویرایش کنید، تصاویر دوباره
                    آپلود می‌شوند.
                  </p>
                </div>
              </div>
            </section>

            <section className="campaign-form-section">
              <div className="campaign-form-head">
                <span className="campaign-form-step" aria-hidden>
                  ۲
                </span>
                <div className="campaign-form-head-copy">
                  <h4>دسته و شهر</h4>
                  <p>
                    دسته‌ها از خود دیوار می‌آیند (۱۹۲ دسته، کامل). هر دسته فیلدهای اجباری خودش را دارد؛ اگر چیزی
                    لازم باشد کانکتور همان را به‌صورت سؤال برمی‌گرداند. دسته را که عوض کنی، ویژگی‌های دستهٔ قبل پاک
                    می‌شود. دسته‌ای که در این فهرست نیست در دیوار هم وجود ندارد.
                  </p>
                </div>
              </div>
              <div className="form-grid">
                <label>
                  <span>دسته</span>
                  <SearchSelect
                    value={category}
                    onChange={pickCategory}
                    ariaLabel="دسته آگهی"
                    placeholder={catalogLoading ? "در حال بارگذاری…" : "انتخاب دسته"}
                    searchPlaceholder="مثلاً تعمیر لپ‌تاپ، مبل، یخچال"
                    emptyText="دیوار چنین دسته‌ای ندارد؛ همان کلمه را در عنوان آگهی بنویسید"
                    remote
                    onSearch={setCatQuery}
                  >
                    {catChoices.map((l) => (
                      <option key={l.slug} value={l.slug}>
                        {l.path || l.name}
                      </option>
                    ))}
                  </SearchSelect>
                </label>
                <label>
                  <span>شهر</span>
                  <SearchSelect
                    value={cityId}
                    onChange={setCityId}
                    ariaLabel="شهر آگهی"
                    placeholder={catalogLoading ? "در حال بارگذاری…" : "انتخاب شهر"}
                    remote
                    minSearchChars={1}
                    onSearch={searchCities}
                    loading={citySearching}
                    searchPlaceholder="جستجوی شهر"
                    emptyText="شهری پیدا نشد"
                  >
                    {cityChoices.map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.name}
                      </option>
                    ))}
                  </SearchSelect>
                </label>
                {districts.length ? (
                  <label>
                    <span>محله</span>
                    <SearchSelect value={districtId} onChange={setDistrictId} ariaLabel="محله" placeholder="بدون محله">
                      <option value="">بدون محله</option>
                      {districts.map((d) => (
                        <option key={d.id} value={String(d.id)}>
                          {d.name}
                        </option>
                      ))}
                    </SearchSelect>
                  </label>
                ) : null}
                <div className="full divar-point">
                  <span>نقطهٔ روی نقشهٔ دیوار</span>
                  <strong>
                    {city ? `${faNum(Number(city.latitude.toFixed(4)))} ، ${faNum(Number(city.longitude.toFixed(4)))}` : "با انتخاب شهر پر می‌شود"}
                  </strong>
                </div>
              </div>
            </section>

            {needs.length ? (
              <section className="campaign-form-section is-needs">
                <div className="campaign-form-head">
                  <span className="campaign-form-step" aria-hidden>
                    ✦
                  </span>
                  <div className="campaign-form-head-copy">
                    <h4>پرسش‌های دیوار برای این دسته</h4>
                    <p>
                      این فیلدها فقط روی همان برگهٔ جادوگر دیده می‌شوند؛ جواب را که بفرستید، کانکتور از همان‌جا ادامه
                      می‌دهد.
                    </p>
                  </div>
                </div>
                <div className="form-grid">
                  {needs.map((n) => (
                    <NeedField key={n.key} need={n} value={answers[n.key]} onChange={(v) => setAnswers((cur) => ({ ...cur, [n.key]: v }))} />
                  ))}
                </div>
              </section>
            ) : null}

            <section className="campaign-form-section">
              <div className="campaign-form-head">
                <span className="campaign-form-step" aria-hidden>
                  ۳
                </span>
                <div className="campaign-form-head-copy">
                  <h4>قیمت و تماس</h4>
                  <p>قیمتِ داخل آگهی با تعرفت انتشار فرق دارد؛ مبلغ کسرشده را دیوار بعد از ثبت اعلام می‌کند.</p>
                </div>
              </div>
              <div className="form-grid">
                <label>
                  <span>قیمت (تومان، اختیاری)</span>
                  <input inputMode="numeric" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="مثلاً ۲۵۰۰۰۰" />
                </label>
                <div className="divar-switches">
                  <Switch label="نمایش شمارهٔ تماس" checked={callEnabled} onChange={setCallEnabled} />
                  <Switch label="اجازهٔ چت در دیوار" checked={chatEnabled} onChange={setChatEnabled} />
                </div>
              </div>
            </section>

            <div className="divar-form-actions">
              <Button variant="secondary" onClick={onCancel}>
                انصراف
              </Button>
              <Button loading={saving || busy} disabled={locked} onClick={() => void submit()}>
                {initial ? "ذخیره و ارسال به کانکتور" : "ذخیره آگهی"}
              </Button>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}

/** One field the wizard asked for, drawn from what the render told us about it. */
function NeedField({
  need,
  value,
  onChange
}: {
  need: Need;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const options = (need.options || []).map(optionLabel).filter((o) => o.value !== "");
  const allowed = (need.allowed || []).map((a) => ({ value: String(a), display: String(a) }));
  const choices = options.length ? options : allowed;
  const ftype = need.ftype || "";
  const text = value === undefined || value === null ? "" : String(value);

  if (need.supports === false) {
    return (
      <label className="full divar-need-unsupported">
        <span>
          {need.title || need.key}
          {need.required ? " (اجباری)" : ""}
        </span>
        <input value={text} readOnly placeholder={ftype || "نوع فیلد ناشناخته"} />
        <p className="divar-hint">
          شکل این فیلد را هنوز نمی‌دانیم؛ اگر پرش کنید دیوار جواب را نادیده می‌گیرد. با پشتیبانی هماهنگ کنید یا
          دستهٔ دیگری انتخاب کنید.
        </p>
      </label>
    );
  }

  if (ftype === "boolean") {
    return (
      <div className="divar-need-bool">
        <Switch label={need.title || need.key} checked={value === true || value === "true"} onChange={onChange} />
      </div>
    );
  }

  if (ftype === "point") {
    const point = (value || {}) as { latitude?: number; longitude?: number };
    return (
      <div className="full divar-need-point">
        <span>{need.title || need.key}</span>
        <div className="divar-need-point-row">
          <input
            inputMode="decimal"
            placeholder="عرض جغرافیایی"
            value={point.latitude ?? ""}
            onChange={(e) => onChange({ ...point, latitude: Number(e.target.value) })}
          />
          <input
            inputMode="decimal"
            placeholder="طول جغرافیایی"
            value={point.longitude ?? ""}
            onChange={(e) => onChange({ ...point, longitude: Number(e.target.value) })}
          />
        </div>
        <p className="divar-hint">این نقطه را از شهر انتخاب‌شده می‌گیریم؛ فقط اگر دیوار جای دقیق‌تری می‌خواهد عوضش کنید.</p>
      </div>
    );
  }

  if (ftype === "repeated_string") {
    return <RepeatedField need={need} choices={choices} value={value} onChange={onChange} />;
  }

  if (choices.length) {
    return (
      <label>
        <span>
          {need.title || need.key}
          {need.required ? " (اجباری)" : ""}
        </span>
        <SearchSelect
          value={text}
          onChange={onChange}
          ariaLabel={need.title || need.key}
          placeholder="انتخاب…"
          searchPlaceholder="جستجو"
        >
          {choices.map((c) => (
            <option key={c.value} value={c.value}>
              {c.display}
            </option>
          ))}
        </SearchSelect>
        {need.message ? <p className="divar-hint">{need.message}</p> : null}
      </label>
    );
  }

  const long = (need.max_length || 0) > 200 || (need.min_length || 0) > 80;
  return (
    <label className={long ? "full" : undefined}>
      <span>
        {need.title || need.key}
        {need.required ? " (اجباری)" : ""}
        {need.min_length ? ` — حداقل ${faNum(need.min_length)} نویسه` : ""}
      </span>
      {long ? (
        <textarea rows={4} value={text} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input
          inputMode={ftype === "integer" ? "numeric" : "text"}
          maxLength={need.max_length || undefined}
          value={text}
          onChange={(e) => onChange(ftype === "integer" ? asciiDigits(e.target.value) : e.target.value)}
        />
      )}
      {need.message ? <p className="divar-hint">{need.message}</p> : null}
    </label>
  );
}

/* ------------------------------------------------------- دو مودال تأیید جدا */

function PublishModal({
  ad,
  busy,
  accountLabel,
  cityName,
  onClose,
  onConfirm
}: {
  ad: DivarAd | null;
  busy: boolean;
  accountLabel: string;
  cityName: string;
  onClose: () => void;
  onConfirm: (ad: DivarAd) => Promise<void>;
}) {
  const [ok, setOk] = useState(false);
  useEffect(() => {
    if (ad) setOk(false);
  }, [ad?.id]);

  return (
    <Modal
      open={!!ad}
      title="ارسال به دیوار"
      onClose={onClose}
      presentation="dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            انصراف
          </Button>
          <Button disabled={!ok || busy} loading={busy} onClick={() => ad && void onConfirm(ad)}>
            ارسال به دیوار
          </Button>
        </>
      }
    >
      {ad ? (
        <div className="divar-confirm">
          <h4>{ad.title || "بدون عنوان"}</h4>
          <ul className="divar-confirm-facts">
            <li>
              <span>شماره</span>
              <strong>{accountLabel || "—"}</strong>
            </li>
            <li>
              <span>شهر</span>
              <strong>{cityName || "—"}</strong>
            </li>
            <li>
              <span>برگهٔ آخر</span>
              <strong>{ad.step_label || `برگهٔ ${faNum(ad.page)}`}</strong>
            </li>
            <li>
              <span>تعرفه‌ای که دیوار گفته</span>
              <strong>{ad.tariff_amount ? toman(ad.tariff_amount) : "هنوز اعلام نشده"}</strong>
            </li>
          </ul>
          {ad.tariff_note ? <p className="divar-confirm-note">{ad.tariff_note}</p> : null}
          <p className="divar-confirm-free">
            این مرحله در دیوار رایگان است: آگهی ثبت می‌شود و یک سفارش برایتان ساخته می‌شود. پول فقط وقتی کسر
            می‌شود که جداگانه «پرداخت و انتشار» را بزنید.
          </p>
          <Switch label="می‌دانم این آگهی روی دیوار ثبت می‌شود" checked={ok} onChange={setOk} />
        </div>
      ) : null}
    </Modal>
  );
}

function PayModal({
  ad,
  busy,
  wallet,
  onClose,
  onConfirm
}: {
  ad: DivarAd | null;
  busy: boolean;
  wallet: WalletRow | null;
  onClose: () => void;
  onConfirm: (ad: DivarAd, amount: number) => Promise<void>;
}) {
  const [typed, setTyped] = useState("");
  const [ok, setOk] = useState(false);
  useEffect(() => {
    setTyped("");
    setOk(false);
  }, [ad?.id]);

  const amount = ad?.tariff_amount || 0;
  const typedNumber = Number(asciiDigits(typed) || 0);
  const matches = typedNumber === amount && amount > 0;
  const short = wallet && wallet.hosting !== "edge" && wallet.wallet_checked_at && wallet.wallet_toman < amount;
  const costs = (ad?.cost_ids || []).map((c) => String(c)).join("، ");

  return (
    <Modal
      open={!!ad}
      title="پرداخت و انتشار"
      onClose={onClose}
      presentation="dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            انصراف
          </Button>
          <Button
            disabled={!matches || !ok || busy}
            loading={busy}
            onClick={() => ad && void onConfirm(ad, typedNumber)}
          >
            پرداخت {amount ? toman(amount) : ""}
          </Button>
        </>
      }
    >
      {ad ? (
        <div className="divar-confirm">
          <div className="divar-pay-amount">
            <span>مبلغی که دیوار خواسته</span>
            <strong>{toman(amount)}</strong>
            {costs ? <em>هزینه‌ها: {costs}</em> : null}
          </div>
          <p className="divar-confirm-warn">
            این کلیک غیرقابل بازگشت است؛ مبلغ از کیف‌پول بازارپیِ همین شماره کسر می‌شود. اگر پشیمان شدید،
            انصراف بزنید — آگهیِ پرداخت‌نشده خودش منقضی می‌شود.
          </p>
          {wallet ? (
            <div className="divar-pay-wallet">
              <span>موجودی این شماره</span>
              <strong className={short ? "is-bad" : undefined}>
                {wallet.hosting === "edge"
                  ? "روی لپ‌تاپ مشتری — قابل خواندن نیست"
                  : wallet.wallet_checked_at
                    ? toman(wallet.wallet_toman)
                    : "هنوز خوانده نشده"}
              </strong>
              {short ? <em>کمتر از مبلغ آگهی است؛ اول کیف‌پول را شارژ کنید.</em> : null}
            </div>
          ) : null}
          <label className="divar-pay-echo">
            <span>مبلغ را دوباره بنویسید ({faNum(amount)})</span>
            <input inputMode="numeric" value={typed} onChange={(e) => setTyped(e.target.value)} />
            {!matches && typed ? <em>عدد با تعرفهٔ دیوار هم‌خوان نیست.</em> : null}
          </label>
          <Switch label="تأیید می‌کنم که این مبلغ کسر شود" checked={ok} onChange={setOk} />
        </div>
      ) : null}
    </Modal>
  );
}


/** A multi-value field («تخصص‌ها»): chips the operator adds from Divar's own list or types outright. */
function RepeatedField({
  need,
  choices,
  value,
  onChange
}: {
  need: Need;
  choices: { value: string; display: string }[];
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const list = Array.isArray(value) ? value.map((v) => String(v)) : value ? [String(value)] : [];
  const [pick, setPick] = useState("");
  return (
    <div className="full divar-need-list">
      <span>
        {need.title || need.key}
        {need.required ? " (اجباری)" : ""}
      </span>
      <div className="divar-need-list-row">
        {choices.length ? (
          <SearchSelect
            value={pick}
            onChange={setPick}
            ariaLabel={`افزودن به ${need.title || need.key}`}
            placeholder="انتخاب…"
          >
            {choices.map((c) => (
              <option key={c.value} value={c.value}>
                {c.display}
              </option>
            ))}
          </SearchSelect>
        ) : (
          <input value={pick} onChange={(e) => setPick(e.target.value)} placeholder="یک مورد بنویسید" />
        )}
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            if (!pick) return;
            if (!list.includes(pick)) onChange([...list, pick]);
            setPick("");
          }}
        >
          افزودن
        </Button>
      </div>
      {list.length ? (
        <div className="divar-chips">
          {list.map((v) => (
            <button
              className="divar-chip"
              key={v}
              type="button"
              title="حذف"
              onClick={() => onChange(list.filter((x) => x !== v))}
            >
              {choices.find((c) => c.value === v)?.display || v} ×
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
