"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetClose, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { NextDeadline } from "./deadline";
import { MainNav } from "./main-nav";
import { Wordmark } from "./wordmark";

const DESK = "(min-width: 901px)";

export function MobileMenu() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);

  // Widening the window brings the links back into the bar, so the open menu has to go.
  useEffect(() => {
    const desk = window.matchMedia(DESK);
    const closeOnDesk = () => desk.matches && setOpen(false);
    desk.addEventListener("change", closeOnDesk);
    return () => desk.removeEventListener("change", closeOnDesk);
  }, []);

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="Menu" className="-mr-3 desk:hidden">
          <svg width="20" height="14" viewBox="0 0 20 14" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M0 1h20M0 7h20M0 13h20" />
          </svg>
        </Button>
      </SheetTrigger>
      <SheetContent aria-describedby={undefined}>
        <SheetTitle className="sr-only">Menu</SheetTitle>
        <div className="flex h-(--bar) shrink-0 items-center justify-between px-(--sheet-pad)">
          <Wordmark onNavigate={close} />
          <SheetClose asChild>
            <Button variant="ghost" size="icon" aria-label="Close menu" className="-mr-3">
              <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path d="m1 1 14 14M15 1 1 15" />
              </svg>
            </Button>
          </SheetClose>
        </div>
        <MainNav onNavigate={close} className="flex-col px-1 py-3 *:h-12 *:text-lead" />
        <NextDeadline className="mt-auto px-(--sheet-pad) py-5" />
      </SheetContent>
    </Sheet>
  );
}
