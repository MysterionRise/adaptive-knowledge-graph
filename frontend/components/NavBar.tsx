'use client';

import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { AlertCircle, Menu, Network, X } from 'lucide-react';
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

const isActive = (pathname: string, href: string) =>
  pathname === href || pathname.startsWith(`${href}/`);

/**
 * Site-wide navigation with the subject picker, rendered by the root layout on every page.
 *
 * Below the md breakpoint the links and the picker sit in a menu that a button opens. From md
 * up they sit in the bar, and the list scrolls sideways when it does not fit.
 */
export default function NavBar() {
  const pathname = usePathname() ?? '';
  // Path the menu was opened on: the menu is closed on any other page.
  const [openFor, setOpenFor] = useState<string | null>(null);
  const isOpen = openFor === pathname;
  // The picker sits in the closed menu below md, so the bar names its load failure too
  const [subjectsFailed, setSubjectsFailed] = useState(false);

  const menuId = useId();
  const navRef = useRef<HTMLElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const activeLink = NAV_LINKS.find(({ href }) => isActive(pathname, href));

  const closeMenu = (returnFocus: boolean) => {
    setOpenFor(null);
    if (returnFocus) buttonRef.current?.focus();
  };
  const requestClose = useEffectEvent(closeMenu);

  // The panel is about to be hidden: focus in it moves to the menu button, so it is not lost.
  const keepFocusInBar = () => {
    if (panelRef.current?.contains(document.activeElement)) buttonRef.current?.focus();
  };

  // Back and Forward close the menu, so it is not open again on a return to the page it was opened
  // on. Always listening: the router can show the other page before the event arrives.
  const handlePopState = useEffectEvent(() => {
    if (isOpen) keepFocusInBar();
    setOpenFor(null);
  });
  useEffect(() => {
    const listener = () => handlePopState();
    window.addEventListener('popstate', listener);
    return () => window.removeEventListener('popstate', listener);
  }, []);

  // The page changed while the menu was open on the previous one. A layout effect, so it runs
  // before the browser takes focus away from the hidden panel.
  const handlePageChange = useEffectEvent(() => {
    if (openFor !== null && openFor !== pathname) keepFocusInBar();
  });
  useLayoutEffect(() => {
    handlePageChange();
  }, [pathname]);

  // Crossing the md breakpoint hides either the menu button or the menu (reaching md closes it).
  // Focus on the one that is hidden moves to the other: from the button to the current page's
  // link in the bar (or the first link), and from the bar's links or picker to the button.
  const moveFocusAcrossBreakpoint = useEffectEvent((desktop: boolean, from: Element | null) => {
    const panel = panelRef.current;
    const button = buttonRef.current;
    if (!from || !panel || !button) return;
    if (desktop && from === button) {
      const link =
        panel.querySelector<HTMLElement>('a[aria-current="page"]') ??
        panel.querySelector<HTMLElement>('a[href]');
      link?.focus();
    } else if (!desktop && !isOpen && panel.contains(from)) {
      button.focus();
    }
  });
  const handleBreakpoint = useEffectEvent((desktop: boolean) => {
    if (desktop && isOpen) closeMenu(false);
    // A browser that has not taken focus from the hidden element yet
    moveFocusAcrossBreakpoint(desktop, document.activeElement);
  });
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const nav = navRef.current;
    const query = window.matchMedia(DESKTOP_QUERY);
    // Whether the window is md or wider, as the last change event reported it
    let desktop = query.matches;
    const handleChange = (event: MediaQueryListEvent) => {
      desktop = event.matches;
      handleBreakpoint(event.matches);
    };
    // Chromium takes focus from the hidden element before it reports the change: focus leaves for
    // nowhere, and the query no longer gives what the last change event reported.
    const handleFocusOut = (event: FocusEvent) => {
      if (query.matches === desktop) return;
      const from = event.target instanceof Element ? event.target : null;
      queueMicrotask(() => {
        if (document.activeElement && document.activeElement !== document.body) return;
        moveFocusAcrossBreakpoint(query.matches, from);
      });
    };

    query.addEventListener('change', handleChange);
    nav?.addEventListener('focusout', handleFocusOut);
    return () => {
      query.removeEventListener('change', handleChange);
      nav?.removeEventListener('focusout', handleFocusOut);
    };
  }, []);

  // While the menu is open: focus its first link, and close it on Escape and on a click or focus
  // outside the navigation.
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

    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('pointerdown', handleOutside);
    document.addEventListener('focusin', handleOutside);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('pointerdown', handleOutside);
      document.removeEventListener('focusin', handleOutside);
    };
  }, [isOpen]);

  // From md up the list scrolls when it does not fit. When a page opens, the list scrolls just
  // enough to show the current page's link, and again when the list gets narrower before the
  // user scrolls it (the subject picker loads after the page). A scroll the user makes is kept
  // until the next page.
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    // Where the list was when the link was last revealed
    let revealedAt = list.scrollLeft;
    const revealActiveLink = () => {
      const link = list.querySelector<HTMLElement>('[aria-current="page"]');
      if (link && list.scrollWidth > list.clientWidth) {
        const listBox = list.getBoundingClientRect();
        const linkBox = link.getBoundingClientRect();
        // Whole pixels, rounded so that the link ends up inside: the browser rounds a fractional
        // scroll position, and rounding the wrong way leaves part of a pixel of the link cut off
        if (linkBox.left < listBox.left) {
          list.scrollLeft = Math.floor(list.scrollLeft - (listBox.left - linkBox.left));
        } else if (linkBox.right > listBox.right) {
          list.scrollLeft = Math.ceil(list.scrollLeft + (linkBox.right - listBox.right));
        }
      }
      revealedAt = list.scrollLeft;
    };

    revealActiveLink();
    if (typeof ResizeObserver !== 'function') return;
    const observer = new ResizeObserver(() => {
      // A wider list can scroll less far, and the browser lowers scrollLeft to match
      const maxScroll = Math.max(0, list.scrollWidth - list.clientWidth);
      if (Math.abs(list.scrollLeft - Math.min(revealedAt, maxScroll)) > 1) {
        // The user scrolled the list, or focus moved to a link out of view
        observer.disconnect();
        return;
      }
      revealActiveLink();
    });
    // A scroll the code did not make ends the reveal for this page. The observer sees a
    // narrower or wider list first, so a scroll the browser lowers is taken in by then; this
    // catches a user scroll that a later resize would hide (a list that fits has no scroll).
    const handleScroll = () => {
      if (Math.abs(list.scrollLeft - revealedAt) > 1) observer.disconnect();
    };
    list.addEventListener('scroll', handleScroll);
    observer.observe(list);
    return () => {
      observer.disconnect();
      list.removeEventListener('scroll', handleScroll);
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
          {/* From 420 px to md (large phones, tablets, 200% zoom) the bar names the page */}
          {activeLink && (
            <p className="hidden min-w-0 truncate text-sm font-medium text-white min-[420px]:block">
              <span className="sr-only">Current page: </span>
              {activeLink.label}
            </p>
          )}
          {subjectsFailed && (
            <p
              role="alert"
              className="flex flex-shrink-0 items-center gap-1.5 text-sm font-medium text-red-300"
            >
              <AlertCircle className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
              {/* From sm (640 px) there is room for the text */}
              <span className="sr-only sm:not-sr-only">Couldn&apos;t load subjects</span>
              <span className="sr-only"> (Retry is in the menu)</span>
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
          {/* The list scrolls on narrow screens; the container must not clip the picker's listbox.
              The padding at the end lets it scroll past the last link: the browser rounds the
              scroll range to whole pixels, which could leave part of a pixel of that link out.
              The negative margin takes the padding back out of the list's width, so the links
              fit from the same window width as without it (no scrollbar for padding alone). */}
          <ul
            ref={listRef}
            className="flex flex-col gap-1 md:min-w-0 md:flex-1 md:flex-row md:items-center md:overflow-x-auto md:-mr-1 md:pr-1"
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
          {/* Below md a click outside the menu closes the menu and the subject list, and reaches
              what was clicked: the picker's backdrop, which takes that click, is left out */}
          <SubjectPicker
            className="ml-auto mt-3 shrink-0 md:mt-0"
            listboxClassName="left-0 md:left-auto md:right-0"
            backdropClassName="hidden md:block"
            onLoadFailedChange={setSubjectsFailed}
          />
        </div>
      </div>
    </nav>
  );
}
