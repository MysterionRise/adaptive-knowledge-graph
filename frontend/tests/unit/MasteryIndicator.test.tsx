import { render, screen } from '@testing-library/react';
import MasteryIndicator from '@/components/MasteryIndicator';

describe('MasteryIndicator', () => {
  describe('Compact Mode', () => {
    it('renders compact indicator', () => {
      render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          compact={true}
        />
      );

      expect(screen.getByText('50%')).toBeInTheDocument();
      expect(screen.getByText('Medium')).toBeInTheDocument();
    });

    it('shows correct mastery percentage', () => {
      render(
        <MasteryIndicator
          mastery={0.75}
          targetDifficulty="hard"
          compact={true}
        />
      );

      expect(screen.getByText('75%')).toBeInTheDocument();
    });

    it('shows easy difficulty badge', () => {
      render(
        <MasteryIndicator
          mastery={0.2}
          targetDifficulty="easy"
          compact={true}
        />
      );

      expect(screen.getByText('Easy')).toBeInTheDocument();
    });

    it('shows hard difficulty badge', () => {
      render(
        <MasteryIndicator
          mastery={0.9}
          targetDifficulty="hard"
          compact={true}
        />
      );

      expect(screen.getByText('Hard')).toBeInTheDocument();
    });
  });

  describe('Full Mode', () => {
    it('renders full indicator by default', () => {
      render(
        <MasteryIndicator
          mastery={0.6}
          targetDifficulty="medium"
        />
      );

      expect(screen.getByText('Personalized for You')).toBeInTheDocument();
      expect(screen.getByText('60%')).toBeInTheDocument();
    });

    it('shows topic when provided', () => {
      render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          topic="American Revolution"
        />
      );

      expect(screen.getByText(/Topic:/)).toBeInTheDocument();
      expect(screen.getByText('American Revolution')).toBeInTheDocument();
    });

    it('shows adapting message when showAdaptingMessage is true', () => {
      render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          showAdaptingMessage={true}
        />
      );

      expect(screen.getByText('Adapting')).toBeInTheDocument();
      expect(
        screen.getByText('Questions are tailored to your current proficiency level')
      ).toBeInTheDocument();
    });

    it('hides adapting message when showAdaptingMessage is false', () => {
      render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          showAdaptingMessage={false}
        />
      );

      expect(screen.queryByText('Adapting')).not.toBeInTheDocument();
      expect(screen.getByText('Your Progress')).toBeInTheDocument();
    });

    it('shows target difficulty with label', () => {
      render(
        <MasteryIndicator
          mastery={0.8}
          targetDifficulty="hard"
        />
      );

      expect(screen.getByText(/Hard Difficulty/)).toBeInTheDocument();
    });
  });

  describe('Color Coding', () => {
    it('uses the to-learn colour for low mastery (< 0.4)', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.2}
          targetDifficulty="easy"
          compact={true}
        />
      );

      expect(container.querySelector('circle.stroke-gray-300')).toBeInTheDocument();
    });

    it('uses the in-progress colour for medium mastery (0.4-0.7)', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.55}
          targetDifficulty="medium"
          compact={true}
        />
      );

      expect(container.querySelector('circle.stroke-blue-500')).toBeInTheDocument();
    });

    // Until #350 a level of 0.7 alone was "mastered". Mastered now needs the answers behind
    // it (rule mastered-v1): at least 5, at least 80% of them correct.
    it('uses the mastered colour for high mastery with enough answers', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.85}
          attempts={5}
          correctAttempts={5}
          targetDifficulty="hard"
          compact={true}
        />
      );

      expect(container.querySelector('circle.stroke-emerald-500')).toBeInTheDocument();
      expect(container.querySelector('.h-full.bg-emerald-500')).not.toBeInTheDocument();
    });

    it('colours the progress bar of the full indicator the same way', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.7}
          attempts={5}
          correctAttempts={4}
          targetDifficulty="hard"
        />
      );

      expect(container.querySelector('circle.stroke-emerald-500')).toBeInTheDocument();
      expect(container.querySelector('.h-full.bg-emerald-500')).toBeInTheDocument();
    });

    it('does not colour two correct answers as mastered', () => {
      // 0.3 -> 0.615 -> 0.855: a high level, but only two answers
      const { container } = render(
        <MasteryIndicator
          mastery={0.855}
          attempts={2}
          correctAttempts={2}
          targetDifficulty="hard"
        />
      );

      expect(container.querySelector('circle.stroke-blue-500')).toBeInTheDocument();
      expect(container.querySelector('.h-full.bg-blue-500')).toBeInTheDocument();
      expect(container.querySelector('.stroke-emerald-500, .bg-emerald-500')).not.toBeInTheDocument();
    });

    it('does not colour a level without answers as mastered', () => {
      const { container } = render(<MasteryIndicator mastery={0.9} targetDifficulty="hard" />);

      expect(container.querySelector('circle.stroke-blue-500')).toBeInTheDocument();
    });

    it("uses the API's band", () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.95}
          attempts={10}
          correctAttempts={10}
          band="in_progress"
          targetDifficulty="hard"
          compact={true}
        />
      );

      expect(container.querySelector('circle.stroke-blue-500')).toBeInTheDocument();
    });
  });

  describe('Evidence', () => {
    it('shows the band and the answers the mastery rests on', () => {
      render(
        <MasteryIndicator
          mastery={0.62}
          attempts={3}
          correctAttempts={2}
          band="in_progress"
          targetDifficulty="medium"
        />
      );

      expect(screen.getByText('3 answers, 2 correct', { exact: false })).toHaveTextContent(
        'In Progress · 3 answers, 2 correct'
      );
    });

    it('says when no answers are recorded yet', () => {
      render(
        <MasteryIndicator mastery={0.3} attempts={0} correctAttempts={0} targetDifficulty="easy" />
      );

      expect(screen.getByText('No answers yet', { exact: false })).toHaveTextContent(
        'To Learn · No answers yet'
      );
    });

    it('shows a mastered concept with its answers', () => {
      render(
        <MasteryIndicator
          mastery={0.916}
          attempts={5}
          correctAttempts={4}
          band="mastered"
          targetDifficulty="hard"
        />
      );

      expect(screen.getByText('5 answers, 4 correct', { exact: false })).toHaveTextContent(
        'Mastered · 5 answers, 4 correct'
      );
    });

    it('shows no answers without them, nor in the compact indicator', () => {
      const { rerender } = render(<MasteryIndicator mastery={0.5} targetDifficulty="medium" />);
      expect(screen.queryByText(/answers? yet|correct/)).not.toBeInTheDocument();

      rerender(
        <MasteryIndicator
          mastery={0.5}
          attempts={3}
          correctAttempts={2}
          targetDifficulty="medium"
          compact={true}
        />
      );
      expect(screen.queryByText(/correct/)).not.toBeInTheDocument();
    });
  });

  describe('Difficulty Badge Colors', () => {
    it('applies green colors for easy difficulty', () => {
      render(
        <MasteryIndicator
          mastery={0.3}
          targetDifficulty="easy"
          compact={true}
        />
      );

      const badge = screen.getByText('Easy');
      expect(badge).toHaveClass('text-green-700');
    });

    it('applies yellow colors for medium difficulty', () => {
      render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          compact={true}
        />
      );

      const badge = screen.getByText('Medium');
      expect(badge).toHaveClass('text-yellow-700');
    });

    it('applies red colors for hard difficulty', () => {
      render(
        <MasteryIndicator
          mastery={0.8}
          targetDifficulty="hard"
          compact={true}
        />
      );

      const badge = screen.getByText('Hard');
      expect(badge).toHaveClass('text-red-700');
    });
  });

  describe('Progress Bar', () => {
    it('renders progress bar in full mode', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.6}
          targetDifficulty="medium"
        />
      );

      // Find the progress bar by looking for the nested div structure
      const progressBars = container.querySelectorAll('.h-2.bg-gray-200');
      expect(progressBars.length).toBeGreaterThan(0);
    });

    it('progress bar width matches mastery percentage', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.75}
          targetDifficulty="hard"
        />
      );

      // The inner progress bar should have width style
      const innerBar = container.querySelector('.h-full.rounded-full');
      if (innerBar) {
        expect(innerBar).toHaveStyle({ width: '75%' });
      }
    });
  });

  describe('Circular Progress', () => {
    it('renders circular progress in compact mode', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          compact={true}
        />
      );

      const svg = container.querySelector('svg');
      expect(svg).toBeInTheDocument();
    });

    it('renders circular progress in full mode', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          compact={false}
        />
      );

      const svg = container.querySelector('svg');
      expect(svg).toBeInTheDocument();
    });
  });

  describe('Edge Cases', () => {
    it('handles 0% mastery', () => {
      render(
        <MasteryIndicator
          mastery={0}
          targetDifficulty="easy"
          compact={true}
        />
      );

      expect(screen.getByText('0%')).toBeInTheDocument();
    });

    it('handles 100% mastery', () => {
      render(
        <MasteryIndicator
          mastery={1}
          targetDifficulty="hard"
          compact={true}
        />
      );

      expect(screen.getByText('100%')).toBeInTheDocument();
    });

    it('rounds percentage correctly', () => {
      render(
        <MasteryIndicator
          mastery={0.333}
          targetDifficulty="easy"
          compact={true}
        />
      );

      expect(screen.getByText('33%')).toBeInTheDocument();
    });

    it('handles boundary value 0.4', () => {
      render(
        <MasteryIndicator
          mastery={0.4}
          targetDifficulty="medium"
          compact={true}
        />
      );

      expect(screen.getByText('40%')).toBeInTheDocument();
    });

    it('handles boundary value 0.7', () => {
      render(
        <MasteryIndicator
          mastery={0.7}
          targetDifficulty="medium"
          compact={true}
        />
      );

      expect(screen.getByText('70%')).toBeInTheDocument();
    });
  });

  describe('Icons', () => {
    it('renders Target icon in full mode', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
        />
      );

      // Lucide icons render as SVG
      const svgs = container.querySelectorAll('svg');
      expect(svgs.length).toBeGreaterThan(1); // Circular progress + icons
    });

    it('renders Zap icon when adapting', () => {
      const { container } = render(
        <MasteryIndicator
          mastery={0.5}
          targetDifficulty="medium"
          showAdaptingMessage={true}
        />
      );

      // Should have multiple SVGs including icons
      const svgs = container.querySelectorAll('svg');
      expect(svgs.length).toBeGreaterThan(1);
    });
  });
});
