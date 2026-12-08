import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Bot,
  ChevronDown,
  Cpu,
  SlidersHorizontal,
  Terminal,
} from "lucide-react";

export default function StationControls({
  onCommand,
}: {
  onCommand: () => void;
}) {
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        !container.current?.contains(event.target)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [open]);

  return (
    <div
      className="gs-controls"
      ref={container}
      onKeyDown={(event) => {
        if (open && event.key === "Escape") {
          setOpen(false);
          trigger.current?.focus();
          event.stopPropagation();
        }
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        className="gs-console"
        ref={trigger}
        aria-expanded={open}
        aria-controls="gs-controls-links"
        onClick={() => setOpen(!open)}
      >
        <SlidersHorizontal size={15} />
        控制台
        <ChevronDown size={13} />
      </button>
      <nav
        className="gs-controls-links"
        id="gs-controls-links"
        aria-label="控制台入口"
        hidden={!open}
      >
        <button
          onClick={() => {
            setOpen(false);
            onCommand();
          }}
        >
          <Terminal size={16} />
          卫星任务指令
        </button>
        <p>QwenPaw 高级管理</p>
        <Link to="/agents">
          <Bot size={16} />
          智能体管理
        </Link>
        <Link to="/models">
          <Cpu size={16} />
          模型设置
        </Link>
      </nav>
    </div>
  );
}
