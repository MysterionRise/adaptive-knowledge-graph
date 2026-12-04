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
// Escape itself.
jest.mock('@/components/SubjectPicker', () => function MockSubjectPicker() {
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
      const originalMatchMedia = window.matchMedia;

      beforeEach(() => {
        listeners = [];
        window.matchMedia = jest.fn(
          (query: string) =>
            ({
              matches: false,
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

      it('closes when the window reaches the breakpoint', () => {
        render(<NavBar />);
        openMenu();
        expect(window.matchMedia).toHaveBeenCalledWith('(min-width: 768px)');

        act(() => listeners.forEach((listener) => listener({ matches: false })));
        expect(menuButton()).toHaveAttribute('aria-expanded', 'true');

        act(() => listeners.forEach((listener) => listener({ matches: true })));
        expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
        expect(listeners).toEqual([]);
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

    it('scrolls the link of the current page into view, clear of the fade', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });

      render(<NavBar />);

      // The link's right edge ends 24 px (the fade) inside the list's right edge
      expect(list().scrollLeft).toBe(294);
    });

    it('scrolls no further than the end of the list', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 900, right: 960 });

      render(<NavBar />);

      expect(list().scrollLeft).toBe(300);
    });

    it('keeps the link in view when the list gets narrower', () => {
      mockPathname = '/about';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 560, right: 620 });
      render(<NavBar />);
      expect(list().scrollLeft).toBe(0);

      // The subject picker has loaded and is wider than its placeholder
      boxes.set('list', { left: 250, right: 610 });
      resize(list());

      expect(list().scrollLeft).toBe(34);
    });

    it('scrolls back to a link before the visible part, on resize and on another page', () => {
      mockPathname = '/comparison';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('Compare', { left: 450, right: 520 });
      const { rerender } = render(<NavBar />);
      expect(list().scrollLeft).toBe(0);
      list().scrollLeft = 300;

      boxes.set('Compare', { left: 100, right: 170 });
      resize(list());
      expect(list().scrollLeft).toBe(126);

      // No further back than the start of the list
      mockPathname = '/graph';
      boxes.set('Graph', { left: -50, right: 10 });
      rerender(<NavBar />);
      expect(list().scrollLeft).toBe(0);

      mockPathname = '/about';
      boxes.set('About', { left: 700, right: 760 });
      rerender(<NavBar />);
      expect(list().scrollLeft).toBe(134);
      // Only the current page's observer is left
      expect(observed.size).toBe(1);
    });

    it('scrolls a link that gets keyboard focus clear of the fade', () => {
      mockPathname = '/graph';
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('Graph', { left: 250, right: 310 });
      boxes.set('Assessment', { left: 600, right: 690 });
      render(<NavBar />);
      expect(list().scrollLeft).toBe(0);

      act(() => link('Assessment').focus());

      expect(list().scrollLeft).toBe(64);
    });

    it('leaves a list that fits alone', () => {
      mockPathname = '/about';
      listWidths = { scrollWidth: 400, clientWidth: 400 };
      boxes.set('list', { left: 250, right: 650 });
      boxes.set('About', { left: 860, right: 920 });

      render(<NavBar />);

      expect(list().scrollLeft).toBe(0);
    });

    describe('fades', () => {
      const FADE_END = 'md:[mask-image:linear-gradient(to_left,transparent,black_1.5rem)]';
      const FADE_START = 'md:[mask-image:linear-gradient(to_right,transparent,black_1.5rem)]';
      const FADE_BOTH =
        'md:[mask-image:linear-gradient(to_right,transparent,black_1.5rem,black_calc(100%_-_1.5rem),transparent)]';
      const fade = () =>
        list()
          .className.split(' ')
          .find((name) => name.includes('mask-image'));
      const scrollTo = (left: number) => {
        list().scrollLeft = left;
        fireEvent.scroll(list());
      };

      it('fades the sides where links are out of view', () => {
        boxes.set('list', { left: 250, right: 650 });
        render(<NavBar />);
        expect(fade()).toBeUndefined();

        // The first size report
        resize(list());
        expect(fade()).toBe(FADE_END);

        scrollTo(150);
        expect(fade()).toBe(FADE_BOTH);

        scrollTo(300);
        expect(fade()).toBe(FADE_START);

        // A wider window: every link fits
        listWidths = { scrollWidth: 400, clientWidth: 400 };
        list().scrollLeft = 0;
        resize(list());
        expect(fade()).toBeUndefined();
      });

      it('treats a fractional position next to an end as that end', () => {
        boxes.set('list', { left: 250, right: 650 });
        render(<NavBar />);

        scrollTo(0.5);
        expect(fade()).toBe(FADE_END);

        scrollTo(299.5);
        expect(fade()).toBe(FADE_START);
      });

      it('follows the scroll position without ResizeObserver', () => {
        // @ts-expect-error jsdom and old browsers have no ResizeObserver
        window.ResizeObserver = undefined;
        boxes.set('list', { left: 250, right: 650 });
        render(<NavBar />);

        scrollTo(150);

        expect(fade()).toBe(FADE_BOTH);
      });
    });
  });
});
