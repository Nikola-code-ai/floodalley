import { fmtTime, minutesLabel } from "../risk";

const HORIZONS = [0, 15, 30, 60, 120, 180];

type Props = {
  horizon: number;
  onHorizon: (m: number) => void;
  replay?: {
    times: string[];
    index: number;
    onIndex: (i: number) => void;
    playing: boolean;
    onPlay: () => void;
    speed: number;
    onSpeed: (s: number) => void;
  };
};

/** Bottom bar: forecast horizon chips (both modes) + the replay scrubber. */
export default function TimeBar({ horizon, onHorizon, replay }: Props) {
  return (
    <div className="timebar">
      {replay && (
        <div className="scrub">
          <button
            className="play"
            onClick={replay.onPlay}
            aria-label={replay.playing ? "Pause replay" : "Play replay"}
          >
            {replay.playing ? "❚❚" : "▶"}
          </button>
          <div className="scrub-track">
            <label htmlFor="scrub" className="scrub-time">
              {fmtTime(replay.times[replay.index], true)}
            </label>
            <input
              id="scrub"
              type="range"
              min={0}
              max={replay.times.length - 1}
              value={replay.index}
              onChange={(e) => replay.onIndex(Number(e.target.value))}
              aria-valuetext={fmtTime(replay.times[replay.index], true)}
            />
          </div>
          <select
            className="speed"
            value={replay.speed}
            onChange={(e) => replay.onSpeed(Number(e.target.value))}
            aria-label="Replay speed"
          >
            <option value={1}>1×</option>
            <option value={3}>3×</option>
            <option value={8}>8×</option>
          </select>
        </div>
      )}
      <div className="horizons" role="radiogroup" aria-label="Show the map for">
        <span className="horizons-label">Map shows</span>
        {HORIZONS.map((m) => (
          <button
            key={m}
            role="radio"
            aria-checked={horizon === m}
            className={`chip ${horizon === m ? "on" : ""}`}
            onClick={() => onHorizon(m)}
          >
            {minutesLabel(m)}
          </button>
        ))}
      </div>
    </div>
  );
}
