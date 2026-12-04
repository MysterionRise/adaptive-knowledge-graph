import { useLayoutEffect } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import NavBar from '@/components/NavBar';

var mockPathname: string | null;
jest.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
}));

// A plain link that stays on the page when clicked (jsdom cannot navigate)
jest.mock('next/link', () => ({
  __esModule: true,
  default: function MockLink({
    href,
    onClick,
    children,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
    return (
      <a
        href={href}
        {...props}
        onClick={(event) => {
          onClick?.(event);
          event.preventDefault();
        }}
      >
        {children}
      </a>
    );
  },
}));

// The real picker requests the subjects from the API. Like the real one, its list handles
// Escape itself. The tests report a load failure through the callback it was given.
var mockReportLoadFailed: ((failed: boolean) => void) | undefined;
jest.mock('@/components/SubjectPicker', () => function MockSubjectPicker({
  onLoadFailedChange,
}: {
  onLoadFailedChange?: (failed: boolean) => void;
}) {
  mockReportLoadFailed = onLoadFailedChange;
  return (
    <div data-testid="subject-picker">
      <button type="button">Subject: US History</button>
      <ul
        role="listbox"
        aria-label="Subjects"
        tabIndex={-1}
        onKeyDown={(event) => {
          if (event.key === 'Escape') event.preventDefault();
        }}
      />
    </div>
  );
});

const nav = () => screen.getByRole('navigation', { name: 'Main' });
const menuButton = () => within(nav()).getByRole('button', { name: 'Menu' });
const menuPanel = () => document.getElementById(menuButton().getAttribute('aria-controls') ?? '');
const link = (name: string) => within(nav()).getByRole('link', { name });

const openMenu = () => fireEvent.click(menuButton());

describe('NavBar', () => {
  beforeEach(() => {
    mockPathname = '/';
  });

  it('renders the subject picker', () => {
    render(<NavBar />);

    expect(within(nav()).getByTestId('subject-picker')).toBeInTheDocument();
  });

  it('links to every page', () => {
    render(<NavBar />);

    const links = within(nav()).getAllByRole('link');
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Adaptive Knowledge Graph', '/'],
      ['Graph', '/graph'],
      ['AI Tutor', '/chat'],
      ['Compare', '/comparison'],
      ['Assessment', '/assessment'],
      ['Demo Status', '/demo-status'],
      ['About', '/about'],
    ]);
  });

  it('marks the home link on the home page', () => {
    render(<NavBar />);

    expect(within(nav()).getByRole('link', { name: 'Adaptive Knowledge Graph' })).toHaveAttribute(
      'aria-current',
      'page'
    );
    expect(within(nav()).getByRole('link', { name: 'Graph' })).not.toHaveAttribute('aria-current');
  });

  it('marks the current page', () => {
    mockPathname = '/comparison';

    render(<NavBar />);

    expect(within(nav()).getByRole('link', { name: 'Compare' })).toHaveAttribute('aria-current', 'page');
    expect(
      within(nav()).getByRole('link', { name: 'Adaptive Knowledge Graph' })
    ).not.toHaveAttribute('aria-current');
  });

  it('marks the section of a nested page', () => {
    mockPathname = '/graph/details';

    render(<NavBar />);

    expect(within(nav()).getByRole('link', { name: 'Graph' })).toHaveAttribute('aria-current', 'page');
  });

  it('marks nothing when the path is unknown', () => {
    mockPathname = null;

    render(<NavBar />);

    expect(within(nav()).queryAllByRole('link').filter((link) => link.hasAttribute('aria-current'))).toEqual([]);
  });

  describe('Current page label', () => {
    const label = () =>
      within(nav()).queryByText(
        (_, element) =>
          element?.tagName === 'P' && element.textContent?.startsWith('Current page:') === true
      );

    it('names the current page next to the menu button', () => {
      mockPathname = '/comparison';

      render(<NavBar />);

      expect(label()).toHaveTextContent('Current page: Compare');
      expect(label()?.closest('a')).toBeNull();
    });

    it('names the section of a nested page', () => {
      mockPathname = '/graph/details';

      render(<NavBar />);

      expect(label()).toHaveTextContent('Current page: Graph');
    });

    it.each([['/'], ['/no-such-page'], [null]])('is left out on %s', (pathname) => {
      mockPathname = pathname;

      render(<NavBar />);

      expect(label()).toBeNull();
    });
  });

  describe('Subjects that failed to load', () => {
    it('are named next to the menu button, outside the menu', () => {
      render(<NavBar />);
      expect(within(nav()).queryByRole('alert')).toBeNull();

      act(() => mockReportLoadFailed?.(true));

      const alert = within(nav()).getByRole('alert');
      expect(alert).toHaveTextContent("Couldn't load subjects (Retry is in the menu)");
      expect(menuPanel()?.contains(alert)).toBe(false);
      expect(alert.nextElementSibling).toBe(menuButton());

      // Loading again, or loaded
      act(() => mockReportLoadFailed?.(false));
      expect(within(nav()).queryByRole('alert')).toBeNull();
    });
  });

  describe('Menu', () => {
    it('has a closed menu button that controls the links and the picker', () => {
      render(<NavBar />);

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      const panel = menuPanel() as HTMLElement;
      expect(panel).not.toBeNull();
      expect(panel).toHaveClass('hidden', 'md:contents');
      expect(within(panel).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Graph',
        'AI Tutor',
        'Compare',
        'Assessment',
        'Demo Status',
        'About',
      ]);
      expect(within(panel).getByTestId('subject-picker')).toBeInTheDocument();
    });

    it('opens and moves focus to its first link', () => {
      render(<NavBar />);

      openMenu();

      expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
      expect(menuPanel()).toHaveClass('block');
      expect(menuPanel()).not.toHaveClass('hidden');
      expect(link('Graph')).toHaveFocus();
    });

    it('closes on Escape and returns focus to the button', () => {
      render(<NavBar />);
      openMenu();

      fireEvent.keyDown(link('Graph'), { key: 'Escape' });

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuPanel()).toHaveClass('hidden');
      expect(menuButton()).toHaveFocus();
    });

    it('stays open when the subject list handled Escape', () => {
      render(<NavBar />);
      openMenu();
      const listbox = within(nav()).getByRole('listbox', { name: 'Subjects' });
      act(() => listbox.focus());

      fireEvent.keyDown(listbox, { key: 'Escape' });

      expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
    });

    it('closes when a link is clicked and returns focus to the button', () => {
      mockPathname = '/about';
      render(<NavBar />);
      openMenu();

      // The current page's link: the path does not change
      fireEvent.click(link('About'));

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
    });

    it('closes when the home link is clicked on the home page', () => {
      render(<NavBar />);
      openMenu();

      fireEvent.click(link('Adaptive Knowledge Graph'));

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
    });

    it('closes when the button is clicked again', () => {
      render(<NavBar />);
      openMenu();

      fireEvent.click(menuButton());

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
    });

    it('closes on another page', () => {
      mockPathname = '/graph';
      const { rerender } = render(<NavBar />);
      openMenu();

      mockPathname = '/about';
      rerender(<NavBar />);

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
    });

    const popState = () =>
      act(() => {
        window.dispatchEvent(new PopStateEvent('popstate'));
      });

    it('stays closed after Back and Forward return to the page it was opened on', () => {
      mockPathname = '/graph';
      const { rerender } = render(<NavBar />);
      openMenu();

      popState();
      mockPathname = '/about';
      rerender(<NavBar />);
      mockPathname = '/graph';
      rerender(<NavBar />);

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
    });

    it('stays closed after Back and Forward when the router shows the page first', () => {
      mockPathname = '/graph';
      const { rerender } = render(<NavBar />);
      openMenu();

      // Back: the router renders the previous page before the popstate event arrives
      mockPathname = '/about';
      rerender(<NavBar />);
      popState();
      // Forward
      mockPathname = '/graph';
      rerender(<NavBar />);
      popState();

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
    });

    it('returns focus from the menu to the button on Back and Forward', () => {
      mockPathname = '/graph';
      render(<NavBar />);
      openMenu();
      expect(link('Graph')).toHaveFocus();

      popState();

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
    });

    it('returns focus from the menu to the button when the router shows the page first', () => {
      mockPathname = '/graph';
      const { rerender } = render(<NavBar />);
      openMenu();
      act(() => link('Compare').focus());

      mockPathname = '/about';
      rerender(<NavBar />);

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
      popState();
      expect(menuButton()).toHaveFocus();
    });

    it('returns focus to the button before the browser takes it from the hidden menu', () => {
      // Like Chromium, which takes focus from a hidden element when it lays out the page: after
      // the layout effects of the components before this one, and before any effects
      function BlurHiddenFocus() {
        useLayoutEffect(() => {
          const active = document.activeElement;
          if (active instanceof HTMLElement && active.closest('.hidden')) active.blur();
        });
        return null;
      }
      mockPathname = '/graph';
      const { rerender } = render(
        <>
          <NavBar />
          <BlurHiddenFocus />
        </>
      );
      openMenu();
      act(() => link('Compare').focus());

      // Another page without Back or Forward, e.g. one that a page opens with router.push()
      mockPathname = '/about';
      rerender(
        <>
          <NavBar />
          <BlurHiddenFocus />
        </>
      );

      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
    });

    it('leaves focus alone on Back and Forward when the menu is closed', () => {
      mockPathname = '/graph';
      const { rerender } = render(<NavBar />);
      // From md up the links are in the bar
      act(() => link('Compare').focus());

      popState();
      expect(link('Compare')).toHaveFocus();
      mockPathname = '/about';
      rerender(<NavBar />);
      expect(link('Compare')).toHaveFocus();
    });

    it('closes on a click or focus outside the navigation without taking focus', () => {
      render(
        <>
          <NavBar />
          <button type="button">Outside</button>
        </>
      );
      const outside = screen.getByRole('button', { name: 'Outside' });

      openMenu();
      fireEvent.pointerDown(link('AI Tutor'));
      expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
      fireEvent.pointerDown(outside);
      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).not.toHaveFocus();

      openMenu();
      act(() => outside.focus());
      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(outside).toHaveFocus();
    });

    it('works with the keyboard alone', async () => {
      const user = userEvent.setup();
      render(<NavBar />);

      await user.tab();
      expect(link('Adaptive Knowledge Graph')).toHaveFocus();
      await user.tab();
      expect(menuButton()).toHaveFocus();

      await user.keyboard('{Enter}');
      expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
      expect(link('Graph')).toHaveFocus();

      for (const name of ['AI Tutor', 'Compare', 'Assessment', 'Demo Status', 'About']) {
        await user.tab();
        expect(link(name)).toHaveFocus();
      }
      await user.tab();
      expect(within(nav()).getByRole('button', { name: 'Subject: US History' })).toHaveFocus();

      await user.tab({ shift: true });
      await user.tab({ shift: true });
      expect(link('Demo Status')).toHaveFocus();
      expect(menuButton()).toHaveAttribute('aria-expanded', 'true');

      await user.keyboard('{Escape}');
      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();

      await user.keyboard(' ');
      expect(link('Graph')).toHaveFocus();
      await user.keyboard('{Enter}');
      expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      expect(menuButton()).toHaveFocus();
    });

    describe('at the md breakpoint', () => {
      type Listener = (event: { matches: boolean }) => void;
      let listeners: Listener[];
      // What the query gives now; the change event can come later
      let desktop: boolean;
      const originalMatchMedia = window.matchMedia;

      beforeEach(() => {
        listeners = [];
        desktop = false;
        window.matchMedia = jest.fn(
          (query: string) =>
            ({
              get matches() {
                return desktop;
              },
              media: query,
              addEventListener: (_: string, listener: Listener) => listeners.push(listener),
              removeEventListener: (_: string, listener: Listener) => {
                listeners = listeners.filter((candidate) => candidate !== listener);
              },
            }) as unknown as MediaQueryList
        );
      });

      afterEach(() => {
        window.matchMedia = originalMatchMedia;
      });

      const crossBreakpoint = (matches: boolean) =>
        act(() => {
          desktop = matches;
          listeners.forEach((listener) => listener({ matches }));
        });

      it('closes when the window reaches the breakpoint', () => {
        const { unmount } = render(<NavBar />);
        openMenu();
        expect(window.matchMedia).toHaveBeenCalledWith('(min-width: 768px)');

        crossBreakpoint(false);
        expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
        expect(link('Graph')).toHaveFocus();

        crossBreakpoint(true);
        expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
        // The link is in the bar now and keeps focus
        expect(link('Graph')).toHaveFocus();

        unmount();
        expect(listeners).toEqual([]);
      });

      it('moves focus from the menu button to the current page in the bar', () => {
        mockPathname = '/assessment';
        render(<NavBar />);
        act(() => menuButton().focus());

        crossBreakpoint(true);

        expect(link('Assessment')).toHaveFocus();
      });

      it('moves focus from the menu button to the first link on the home page', () => {
        render(<NavBar />);
        act(() => menuButton().focus());

        crossBreakpoint(true);

        expect(link('Graph')).toHaveFocus();
      });

      it('moves focus from the bar to the menu button below the breakpoint', () => {
        render(<NavBar />);
        act(() => link('Demo Status').focus());

        crossBreakpoint(false);

        expect(menuButton()).toHaveFocus();
        expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
      });

      // Chromium takes focus from the element that the new width hides before the change event
      it('moves focus from a hidden menu button before the change is reported', async () => {
        mockPathname = '/assessment';
        render(<NavBar />);
        act(() => menuButton().focus());

        desktop = true;
        await act(async () => menuButton().blur());
        expect(link('Assessment')).toHaveFocus();

        crossBreakpoint(true);
        expect(link('Assessment')).toHaveFocus();
      });

      it('moves focus from a hidden link before the change is reported', async () => {
        desktop = true;
        render(<NavBar />);
        act(() => link('Compare').focus());

        desktop = false;
        await act(async () => link('Compare').blur());
        expect(menuButton()).toHaveFocus();

        crossBreakpoint(false);
        expect(menuButton()).toHaveFocus();
      });

      it('leaves focus alone when it leaves without a crossing, or for another element', async () => {
        render(
          <>
            <NavBar />
            <button type="button">Outside</button>
          </>
        );
        const outside = screen.getByRole('button', { name: 'Outside' });

        // A click outside closes the menu, and focus leaves its link for nowhere, at the same width
        openMenu();
        fireEvent.pointerDown(document.body);
        await act(async () => link('Graph').blur());
        expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
        expect(document.body).toHaveFocus();

        // Focus moves on to another element as the width changes
        act(() => menuButton().focus());
        desktop = true;
        await act(async () => outside.focus());
        expect(outside).toHaveFocus();

        // Focus is lost as the width changes, but taken by another element before it is moved
        desktop = false;
        act(() => menuButton().focus());
        desktop = true;
        await act(async () => {
          menuButton().blur();
          outside.focus();
        });
        expect(outside).toHaveFocus();
      });

      it('leaves focus outside the navigation alone', () => {
        render(
          <>
            <NavBar />
            <button type="button">Outside</button>
          </>
        );
        const outside = screen.getByRole('button', { name: 'Outside' });
        act(() => outside.focus());

        crossBreakpoint(true);
        expect(outside).toHaveFocus();
        crossBreakpoint(false);
        expect(outside).toHaveFocus();
      });
    });
  });

  describe('Current page link in a list that scrolls', () => {
    const boxes = new Map<string, { left: number; right: number }>();
    let listWidths: { scrollWidth: number; clientWidth: number };
    // Callbacks of the ResizeObservers that watch an element, by element
    const observed = new Map<Element, () => void>();
    const originalResizeObserver = window.ResizeObserver;

    const resize = (element: Element) =>
      act(() => {
        observed.get(element)?.();
      });

    beforeEach(() => {
      boxes.clear();
      observed.clear();
      window.ResizeObserver = class {
        constructor(private readonly callback: () => void) {}
        observe(element: Element) {
          observed.set(element, this.callback);
        }
        unobserve() {}
        disconnect() {
          for (const [element, callback] of observed) {
            if (callback === this.callback) observed.delete(element);
          }
        }
      } as unknown as typeof ResizeObserver;
      listWidths = { scrollWidth: 700, clientWidth: 400 };
      jest
        .spyOn(Element.prototype, 'getBoundingClientRect')
        .mockImplementation(function (this: Element) {
          const key = this.tagName === 'UL' ? 'list' : (this.textContent ?? '');
          const { left, right } = boxes.get(key) ?? { left: 0, right: 0 };
          return { left, right, x: left, y: 0, top: 0, bottom: 0, width: right - left, height: 0 } as DOMRect;
        });
      jest
        .spyOn(Element.prototype, 'scrollWidth', 'get')
        .mockImplementation(function (this: Element) {
          return this.tagName === 'UL' ? listWidths.scrollWidth : 0;
        });
      jest
        .spyOn(Element.prototype, 'clientWidth', 'get')
        .mockImplementation(function (this: Element) {
          return this.tagName === 'UL' ? listWidths.clientWidth : 0;
        });
    });

    afterEach(() => {
      jest.restoreAllMocks();
      window.ResizeObserver = originalResizeObserver;
    });

    const list = () => within(nav()).getAllByRole('list')[0];

    it('scrolls the link of the current page into view', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });

      render(<NavBar />);

      expect(list().scrollLeft).toBe(270);
    });

    it('scrolls whole pixels that show all of the link', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250.5, right: 650.5 });
      boxes.set('About', { left: 860.25, right: 920.25 });
      const { rerender } = render(<NavBar />);
      // 269.75 pixels would leave part of a pixel cut off once the browser rounds it down
      expect(list().scrollLeft).toBe(270);

      mockPathname = '/graph';
      boxes.set('Graph', { left: 100.25, right: 160.25 });
      rerender(<NavBar />);
      // 270 - 150.25
      expect(list().scrollLeft).toBe(119);
    });

    it('keeps the link in view when the list gets narrower', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 590, right: 650 });
      render(<NavBar />);
      expect(list().scrollLeft).toBe(0);

      // The subject picker has loaded and is wider than its placeholder
      boxes.set('list', { left: 250, right: 610 });
      resize(list());

      expect(list().scrollLeft).toBe(40);
    });

    it('scrolls back to a link before the visible part on another page', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });
      const { rerender } = render(<NavBar />);
      expect(list().scrollLeft).toBe(270);

      mockPathname = '/graph';
      boxes.set('Graph', { left: -20, right: 40 });
      rerender(<NavBar />);
      expect(list().scrollLeft).toBe(0);
      // Only the current page's observer is left
      expect(observed.size).toBe(1);
    });

    it('leaves the list alone when the link of another page is in view', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });
      const { rerender } = render(<NavBar />);
      expect(list().scrollLeft).toBe(270);

      mockPathname = '/demo-status';
      boxes.set('Demo Status', { left: 500, right: 590 });
      rerender(<NavBar />);
      boxes.set('list', { left: 250, right: 640 });
      resize(list());

      expect(list().scrollLeft).toBe(270);
    });

    it('keeps a scroll the user made until the next page', () => {
      mockPathname = '/graph';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('Graph', { left: 250, right: 310 });
      const { rerender } = render(<NavBar />);
      expect(list().scrollLeft).toBe(0);

      // The user scrolls the list, and the link of the current page leaves the view
      list().scrollLeft = 85;
      boxes.set('Graph', { left: 165, right: 225 });
      // Another subject name in the picker, then a narrower window
      boxes.set('list', { left: 250, right: 640 });
      resize(list());
      expect(list().scrollLeft).toBe(85);
      boxes.set('list', { left: 250, right: 620 });
      resize(list());
      expect(list().scrollLeft).toBe(85);

      // The next page shows its link, and keeps it in view as the list gets narrower
      mockPathname = '/about';
      boxes.set('About', { left: 700, right: 760 });
      rerender(<NavBar />);
      expect(list().scrollLeft).toBe(225);
      boxes.set('About', { left: 560, right: 620 });
      boxes.set('list', { left: 250, right: 600 });
      resize(list());
      expect(list().scrollLeft).toBe(245);
    });

    it('still reveals the link after a wider list lowered the scroll', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });
      render(<NavBar />);
      expect(list().scrollLeft).toBe(270);

      // A wider window: the list can scroll 250 px at most, and the browser lowers the scroll
      listWidths = { scrollWidth: 700, clientWidth: 450 };
      list().scrollLeft = 250;
      boxes.set('list', { left: 250, right: 700 });
      boxes.set('About', { left: 610, right: 670 });
      resize(list());
      expect(list().scrollLeft).toBe(250);

      // Narrower again
      listWidths = { scrollWidth: 700, clientWidth: 400 };
      boxes.set('list', { left: 250, right: 650 });
      resize(list());
      expect(list().scrollLeft).toBe(270);
    });

    it('keeps a scroll the user made while the list fits for a while', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });
      render(<NavBar />);
      expect(list().scrollLeft).toBe(270);

      // The user scrolls back to the start of the list
      list().scrollLeft = 0;
      boxes.set('About', { left: 590, right: 650 });
      fireEvent.scroll(list());

      // A wider window: the list fits, so its scroll is 0 whoever made it
      listWidths = { scrollWidth: 700, clientWidth: 700 };
      boxes.set('list', { left: 250, right: 950 });
      resize(list());
      expect(list().scrollLeft).toBe(0);

      // Narrower again: the scroll stays where the user left it
      listWidths = { scrollWidth: 700, clientWidth: 400 };
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });
      resize(list());
      expect(list().scrollLeft).toBe(0);
    });

    it('leaves a list that fits alone', () => {
      mockPathname = '/about';
      listWidths = { scrollWidth: 400, clientWidth: 400 };
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });

      render(<NavBar />);

      expect(list().scrollLeft).toBe(0);
    });
  });
});
