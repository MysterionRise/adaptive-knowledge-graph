'use client';

import { useEffect, useEffectEvent, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Menu, Network, X } from 'lucide-react';
import SubjectPicker from './SubjectPicker';

const NAV_LINKS = [
  { href: '/graph', label: 'Graph' },
  { href: '/chat', label: 'AI Tutor' },
  { href: '/comparison', label: 'Compare' },
  { href: '/assessment', label: 'Assessment' },
  { href: '/demo-status', label: 'Demo Status' },
  { href: '/about', label: 'About' },
] as const;

// From Tailwind's md breakpoint the links sit in the bar and the menu button is hidden.
const DESKTOP_QUERY = '(min-width: 768px)';

// From md up the list fades out at each side where links are scrolled out of view, so it shows
// that it scrolls. FADE_PX is the width of a fade (1.5rem).
const FADE_PX = 24;
const LIST_FADES = {
  none: '',
  start: 'md:[mask-image:linear-gradient(to_right,transparent,black_1.5rem)]',
  end: 'md:[mask-image:linear-gradient(to_left,transparent,black_1.5rem)]',
  both: 'md:[mask-image:linear-gradient(to_right,transparent,black_1.5rem,black_calc(100%_-_1.5rem),transparent)]',
} as const;
type ListFade = keyof typeof LIST_FADES;

const isActive = (pathname: string, href: string) =>
  pathname === href || pathname.startsWith(`${href}/`);

/**
 * Site-wide navigation with the subject picker, rendered by the root layout on every page.
 *
 * Below the md breakpoint the links and the picker sit in a menu that a button opens. From md
 * up they sit in the bar, and the list scrolls sideways when it does not fit, with a fade at
 * each side where links are out of view.
 */
export default function NavBar() {
  const pathname = usePathname() ?? '';
  // Path the menu was opened on: the menu is closed on any other page.
  const [openFor, setOpenFor] = useState<string | null>(null);
  const isOpen = openFor === pathname;

  const menuId = useId();
  const navRef = useRef<HTMLElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const [listFade, setListFade] = useState<ListFade>('none');

  const activeLink = NAV_LINKS.find(({ href }) => isActive(pathname, href));

  const closeMenu = (returnFocus: boolean) => {
    setOpenFor(null);
    if (returnFocus) buttonRef.current?.focus();
  };
  const requestClose = useEffectEvent(closeMenu);

  // Back and Forward close the menu, so it is not open again on a return to the page it was opened
  // on. Always listening: the router can show the other page before the event arrives.
  useEffect(() => {
    const handlePopState = () => setOpenFor(null);
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  // While the menu is open: focus its first link, and close it on Escape, on a click or focus
  // outside the navigation, and when the window reaches the md breakpoint.
  useEffect(() => {
    if (!isOpen) return;
    const nav = navRef.current;
    const panel = panelRef.current;
    panel?.querySelector<HTMLElement>('a[href]')?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      // The subject picker's list handles its own Escape first
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      requestClose(true);
    };
    const handleOutside = (event: Event) => {
      if (event.target instanceof Node && nav?.contains(event.target)) return;
      requestClose(false);
    };
    const desktop =
      typeof window.matchMedia === 'function' ? window.matchMedia(DESKTOP_QUERY) : null;
    const handleDesktop = (event: MediaQueryListEvent) => {
      if (event.matches) requestClose(false);
    };

    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('pointerdown', handleOutside);
    document.addEventListener('focusin', handleOutside);
    desktop?.addEventListener('change', handleDesktop);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('pointerdown', handleOutside);
      document.removeEventListener('focusin', handleOutside);
      desktop?.removeEventListener('change', handleDesktop);
    };
  }, [isOpen]);

  // From md up the list scrolls when it does not fit: keep the current page's link in view, also
  // when the list gets narrower (a smaller window, or the subject picker once it has loaded), and
  // the link that has keyboard focus. Both stay clear of the fades at the list's edges.
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const revealLink = (link: Element | null) => {
      const maxScroll = list.scrollWidth - list.clientWidth;
      if (!link || maxScroll <= 0) return;
      const listBox = list.getBoundingClientRect();
      const linkBox = link.getBoundingClientRect();
      let target = list.scrollLeft;
      if (linkBox.left < listBox.left + FADE_PX) {
        target -= listBox.left + FADE_PX - linkBox.left;
      } else if (linkBox.right > listBox.right - FADE_PX) {
        target += linkBox.right - (listBox.right - FADE_PX);
      }
      target = Math.min(maxScroll, Math.max(0, target));
      if (target !== list.scrollLeft) list.scrollLeft = target;
    };
    const revealActiveLink = () => revealLink(list.querySelector('[aria-current="page"]'));
    const handleFocusIn = (event: FocusEvent) => {
      if (event.target instanceof HTMLAnchorElement) revealLink(event.target);
    };
    // Fade the sides where links are out of view (1 px of slack for fractional scroll positions)
    const updateFade = () => {
      const maxScroll = list.scrollWidth - list.clientWidth;
      const start = list.scrollLeft > 1;
      const end = list.scrollLeft < maxScroll - 1;
      setListFade(start && end ? 'both' : start ? 'start' : end ? 'end' : 'none');
    };

    revealActiveLink();
    list.addEventListener('focusin', handleFocusIn);
    list.addEventListener('scroll', updateFade, { passive: true });
    // Also reports the list's first size, which sets the first fade
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(() => {
            revealActiveLink();
            updateFade();
          })
        : null;
    observer?.observe(list);
    return () => {
      list.removeEventListener('focusin', handleFocusIn);
      list.removeEventListener('scroll', updateFade);
      observer?.disconnect();
    };
  }, [pathname]);

  return (
    <nav ref={navRef} aria-label="Main" className="relative bg-gray-900 text-gray-100">
      <div className="mx-auto flex h-nav max-w-7xl items-center gap-4 px-4 sm:px-6 lg:px-8">
        <Link
          href="/"
          aria-current={pathname === '/' ? 'page' : undefined}
          onClick={() => {
            if (isOpen) closeMenu(false);
          }}
          className="flex min-w-0 items-center gap-2 py-3 text-sm font-semibold text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 md:flex-shrink-0"
        >
          <Network className="h-5 w-5 flex-shrink-0 text-primary-400" aria-hidden="true" />
          <span className="truncate">Adaptive Knowledge Graph</span>
        </Link>
        <div className="ml-auto flex min-w-0 items-center gap-2 md:hidden">
          {/* From sm to md (a tablet, or 200% zoom) the bar names the current page */}
          {activeLink && (
            <p className="hidden min-w-0 truncate text-sm font-medium text-white sm:block">
              <span className="sr-only">Current page: </span>
              {activeLink.label}
            </p>
          )}
          <button
            ref={buttonRef}
            type="button"
            aria-label="Menu"
            aria-expanded={isOpen}
            aria-controls={menuId}
            onClick={() => (isOpen ? closeMenu(true) : setOpenFor(pathname))}
            className="inline-flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-md text-gray-300 hover:bg-gray-800 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-400"
          >
            {isOpen ? (
              <X className="h-5 w-5" aria-hidden="true" />
            ) : (
              <Menu className="h-5 w-5" aria-hidden="true" />
            )}
          </button>
        </div>
        {/* Below md a panel under the bar; from md up its children are items of the bar's row */}
        <div
          ref={panelRef}
          id={menuId}
          className={`${
            isOpen ? 'block' : 'hidden'
          } absolute inset-x-0 top-full z-30 border-t border-gray-800 bg-gray-900 px-4 pb-4 pt-2 shadow-lg sm:px-6 md:contents`}
        >
          {/* The list scrolls on narrow screens; the container must not clip the picker's listbox */}
          <ul
            ref={listRef}
            className={`flex flex-col gap-1 md:min-w-0 md:flex-1 md:flex-row md:items-center md:overflow-x-auto ${LIST_FADES[listFade]}`}
          >
            {NAV_LINKS.map(({ href, label }) => {
              const active = isActive(pathname, href);
              return (
                <li key={href}>
                  <Link
                    href={href}
                    aria-current={active ? 'page' : undefined}
                    onClick={() => {
                      if (isOpen) closeMenu(true);
                    }}
                    className={`block whitespace-nowrap rounded-md px-3 py-2.5 text-base font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 md:py-1.5 md:text-sm ${
                      active ? 'bg-gray-700 text-white' : 'text-gray-300 hover:bg-gray-800 hover:text-white'
                    }`}
                  >
                    {label}
                  </Link>
                </li>
              );
            })}
          </ul>
          <SubjectPicker
            className="ml-auto mt-3 shrink-0 md:mt-0"
            listboxClassName="left-0 md:left-auto md:right-0"
          />
        </div>
      </div>
    </nav>
  );
}
