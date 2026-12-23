import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-control font-[550] whitespace-nowrap transition-colors duration-150 disabled:cursor-default disabled:text-muted-foreground",
  {
    variants: {
      variant: {
        secondary: "bg-secondary text-secondary-foreground enabled:hover:bg-border",
        ghost: "hover:bg-accent hover:text-accent-foreground",
      },
      size: {
        default: "h-11 px-3 desk:h-8",
        icon: "size-11",
      },
    },
    defaultVariants: { size: "default" },
  },
);

type Variants = VariantProps<typeof buttonVariants>;

export function Button({
  className,
  variant,
  size,
  asChild = false,
  type = "button",
  ...props
}: ComponentProps<"button"> & {
  variant: NonNullable<Variants["variant"]>;
  size?: Variants["size"];
  asChild?: boolean;
}) {
  const Comp = asChild ? Slot.Root : "button";
  return (
    <Comp
      data-slot="button"
      type={asChild ? undefined : type}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}
