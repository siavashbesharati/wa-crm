import type { CSSProperties, HTMLAttributes } from "react";

type IconProps = Omit<HTMLAttributes<HTMLElement>, "children"> & {
  size?: number;
  /** Flip in RTL for directional icons (chevrons, back). */
  directional?: boolean;
};

type FaIconProps = IconProps & {
  icon: string;
  family?: "solid" | "brands";
};

function FaIcon({
  icon,
  family = "solid",
  size = 22,
  directional,
  className = "",
  style,
  ...rest
}: FaIconProps) {
  return (
    <i
      {...rest}
      className={`fa-${family} fa-${icon}${directional ? " icon-dir" : ""} ${className}`.trim()}
      style={{ fontSize: size, ...style } satisfies CSSProperties}
      aria-hidden
    />
  );
}

export function IconHome(p: IconProps) {
  return <FaIcon icon="house" {...p} />;
}

export function IconInbox(p: IconProps) {
  return <FaIcon icon="inbox" {...p} />;
}

export function IconPeople(p: IconProps) {
  return <FaIcon icon="user-group" {...p} />;
}

export function IconTasks(p: IconProps) {
  return <FaIcon icon="list-check" {...p} />;
}

export function IconBell(p: IconProps) {
  return <FaIcon icon="bell" {...p} />;
}

export function IconMore(p: IconProps) {
  return <FaIcon icon="ellipsis" {...p} />;
}

export function IconChevron(p: IconProps) {
  return <FaIcon icon="chevron-left" {...p} directional />;
}

export function IconBack(p: IconProps) {
  return <FaIcon icon="chevron-left" {...p} directional />;
}

export function IconClose(p: IconProps) {
  return <FaIcon icon="xmark" {...p} />;
}

export function IconEdit(p: IconProps) {
  return <FaIcon icon="pen" {...p} />;
}

export function IconSearch(p: IconProps) {
  return <FaIcon icon="magnifying-glass" {...p} />;
}

export function IconAd(p: IconProps) {
  return <FaIcon icon="bullhorn" {...p} />;
}

export function IconCampaigns(p: IconProps) {
  return <FaIcon icon="bullhorn" {...p} />;
}

export function IconChannels(p: IconProps) {
  return <FaIcon icon="bell" {...p} />;
}

export function IconSettings(p: IconProps) {
  return <FaIcon icon="gear" {...p} />;
}

export function IconSpark(p: IconProps) {
  return <FaIcon icon="wand-magic-sparkles" {...p} />;
}

export function IconBilling(p: IconProps) {
  return <FaIcon icon="credit-card" {...p} />;
}

export function IconSupport(p: IconProps) {
  return <FaIcon icon="circle-question" {...p} />;
}

export function IconTeam(p: IconProps) {
  return <IconPeople {...p} />;
}

export function IconGroups(p: IconProps) {
  return <FaIcon icon="table-cells-large" {...p} />;
}

export function IconWiki(p: IconProps) {
  return <FaIcon icon="book-open" {...p} />;
}

export function IconLogout(p: IconProps) {
  return <FaIcon icon="right-from-bracket" {...p} directional />;
}

export function IconPlus(p: IconProps) {
  return <FaIcon icon="plus" {...p} />;
}

export function IconPaperclip(p: IconProps) {
  return <FaIcon icon="paperclip" {...p} />;
}

export function IconDownload(p: IconProps) {
  return <FaIcon icon="download" {...p} />;
}

export function IconPhone(p: IconProps) {
  return <FaIcon icon="phone" {...p} />;
}

export function IconCamera(p: IconProps) {
  return <FaIcon icon="camera" {...p} />;
}

export function IconTrash(p: IconProps) {
  return <FaIcon icon="trash-can" {...p} />;
}

export function IconWhatsApp(p: IconProps) {
  return <FaIcon icon="whatsapp" family="brands" {...p} />;
}
