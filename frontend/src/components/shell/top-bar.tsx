import { NextDeadline } from "./deadline";
import { HealthBadge } from "./health-badge";
import { MainNav } from "./main-nav";
import { MobileMenu } from "./mobile-menu";
import { Wordmark } from "./wordmark";

export function TopBar() {
  return (
    <header className="flex h-(--bar) items-center gap-3 px-[calc(var(--sheet-inset)+var(--sheet-pad))] desk:gap-8">
      <Wordmark />
      <MainNav className="max-desk:hidden" />
      <div className="ml-auto flex items-center gap-2.5 desk:gap-6">
        <NextDeadline className="max-desk:hidden" />
        <HealthBadge />
        <MobileMenu />
      </div>
    </header>
  );
}
