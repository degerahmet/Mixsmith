/**
 * Resizable building blocks of the studio workspace (react-resizable-panels v4):
 * groups that remember their sizes, separators, and the panel frame with its chrome.
 */
import { DropdownMenu } from "radix-ui";
import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Group, Separator } from "react-resizable-panels";

import {
  defaultLayout,
  GROUP_IDS,
  type GroupKey,
  layoutSignature,
  PANEL_LABELS,
  PANEL_ORDER,
  type PanelId,
  readLayout,
  writeLayout,
} from "../../../design/workspaceLayout";
import { Button, IconButton } from "../../ui/Button";
import { Icon, type IconName } from "../../ui/Icon";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "../../ui/Menu";
import type { Workspace } from "./useWorkspace";

/** A resizable group whose sizes persist per set of visible panels. */
export function WorkspaceGroup({
  ws,
  group,
  orientation,
  children,
}: {
  ws: Workspace;
  group: GroupKey;
  orientation: "horizontal" | "vertical";
  children: ReactNode;
}) {
  const { mode, version, registerGroup } = ws;
  const ids = ws.ids[group];
  const signature = layoutSignature(group, mode, ids);
  const target = useMemo(
    () => readLayout(signature) ?? defaultLayout(group, mode, ids),
    // `version` re-reads storage after Reset layout.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [signature, version],
  );
  const [initial] = useState(target);
  const applied = useRef(target);

  useLayoutEffect(
    () => registerGroup(group, signature, ids),
    [registerGroup, group, signature, ids],
  );

  // Panels shown or hidden (or a reset): apply the remembered sizes for the new set.
  // The group registers added or removed panels after this render commits, so wait until
  // its panel set matches the target before setting the layout: setLayout throws when the
  // layout names a different number of panels than the group holds.
  useEffect(() => {
    if (applied.current === target) return;
    const wanted = Object.keys(target).sort().join();
    let frame = 0;
    let tries = 0;
    const apply = () => {
      const handle = ws.groupHandle(group);
      if (!handle) return;
      if (Object.keys(handle.getLayout()).sort().join() !== wanted) {
        if (tries++ < 30) frame = requestAnimationFrame(apply);
        return;
      }
      try {
        handle.setLayout(target);
        applied.current = target;
      } catch {
        // Constraints can reject a stored layout; the group keeps its own valid sizes.
      }
    };
    frame = requestAnimationFrame(apply);
    return () => cancelAnimationFrame(frame);
  }, [target, ws, group]);

  return (
    <Group
      id={GROUP_IDS[group]}
      orientation={orientation}
      className="ws-group"
      groupRef={ws.groupRef(group)}
      defaultLayout={initial}
      resizeTargetMinimumSize={{ coarse: 24, fine: 8 }}
      onLayoutChanged={(layout, meta) => {
        // Imperative changes (collapse buttons, maximize) persist themselves.
        if (meta.isUserInteraction) writeLayout(signature, meta.requestedLayout ?? layout);
      }}
    >
      {children}
    </Group>
  );
}

/**
 * A 1px line inside an 8px hit area. Drag to resize, arrow keys when focused, double-click
 * to restore the group's default sizes.
 */
export function WorkspaceSeparator({
  ws,
  group,
  label,
}: {
  ws: Workspace;
  group: GroupKey;
  label: string;
}) {
  return (
    <Separator
      className="ws-separator"
      aria-label={label}
      title={`${label}. Double-click to restore default sizes.`}
      disableDoubleClick
      onDoubleClick={() => ws.resetGroup(group)}
    />
  );
}

interface PanelFrameProps {
  ws: Workspace;
  id: PanelId;
  icon: IconName;
  /** Axis the panel collapses along: "horizontal" panels collapse to a vertical rail. */
  axis: "horizontal" | "vertical";
  title?: string;
  count?: number;
  /** Extra header controls (zoom, hints), left of the chrome buttons. */
  actions?: ReactNode;
  /** No chrome at all (Agent Only rail and conversation). Children keep their position. */
  bare?: boolean;
  closable?: boolean;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}

/** Panel surface with a compact header: title, collapse, maximize or restore, and close. */
export function PanelFrame({
  ws,
  id,
  icon,
  axis,
  title = PANEL_LABELS[id],
  count,
  actions,
  bare = false,
  closable = true,
  className,
  style,
  children,
}: PanelFrameProps) {
  const headingId = useId();
  const collapsed = ws.collapsed.has(id);
  const maximized = ws.maximized === id;
  const rail = !bare && collapsed && axis === "horizontal";

  return (
    <section
      className={["ws-panel", className].filter(Boolean).join(" ")}
      data-panel-id={id}
      data-collapsed={collapsed}
      data-axis={axis}
      data-bare={bare}
      data-maximized={maximized}
      aria-labelledby={bare ? undefined : headingId}
      aria-label={bare ? title : undefined}
      style={style}
    >
      {rail && (
        <button
          type="button"
          className="ws-rail"
          aria-expanded={false}
          aria-label={`Expand ${title}`}
          onClick={() => ws.expand(id)}
        >
          <Icon name={icon} size={16} />
          <span className="ws-rail-label">{title}</span>
        </button>
      )}
      {!bare && (
        <header className="ws-panel-header">
          <h2 id={headingId} className="ws-panel-title">
            <Icon name={icon} size={14} />
            <span className="ws-panel-title-text">{title}</span>
            {count !== undefined && <span className="panel-count">{count}</span>}
          </h2>
          {actions && <div className="ws-panel-actions">{actions}</div>}
          <div className="ws-panel-chrome">
            <IconButton
              icon={axis === "horizontal" ? "chevron-left" : "chevron-down"}
              size="sm"
              className="ws-collapse"
              data-collapsed={collapsed}
              data-axis={axis}
              label={collapsed ? `Expand ${title}` : `Collapse ${title}`}
              aria-expanded={!collapsed}
              onClick={() => ws.toggleCollapsed(id)}
            />
            <IconButton
              icon="maximize"
              size="sm"
              label={maximized ? `Restore layout` : `Maximize ${title}`}
              aria-pressed={maximized}
              onClick={() => ws.toggleMaximized(id)}
            />
            {closable && (
              <IconButton
                icon="x"
                size="sm"
                label={`Close ${title}`}
                onClick={() => ws.toggleVisible(id)}
              />
            )}
          </div>
        </header>
      )}
      <div className="ws-panel-body">{children}</div>
    </section>
  );
}

/** Toolbar "View" menu: show or hide panels, Agent Only, restore, and reset. */
export function ViewMenu({ ws }: { ws: Workspace }) {
  const agent = ws.mode === "agent";
  return (
    <Menu
      trigger={
        <Button variant="ghost" icon="layers" iconEnd="chevron-down">
          View
        </Button>
      }
    >
      <MenuLabel>Panels</MenuLabel>
      {agent ? (
        <DropdownMenu.CheckboxItem
          className="menu-item menu-item-check"
          checked={!ws.collapsed.has("channels")}
          onCheckedChange={() => ws.toggleCollapsed("channels")}
        >
          <span className="menu-check" aria-hidden="true">
            {!ws.collapsed.has("channels") && <Icon name="check" size={15} />}
          </span>
          Channel rail
        </DropdownMenu.CheckboxItem>
      ) : (
        PANEL_ORDER.map((id) => {
          const visible = ws.isVisible(id);
          return (
            <DropdownMenu.CheckboxItem
              key={id}
              className="menu-item menu-item-check"
              checked={visible}
              onCheckedChange={() => ws.toggleVisible(id)}
              onSelect={(event) => event.preventDefault()}
            >
              <span className="menu-check" aria-hidden="true">
                {visible && <Icon name="check" size={15} />}
              </span>
              {PANEL_LABELS[id]}
            </DropdownMenu.CheckboxItem>
          );
        })
      )}
      <MenuSeparator />
      <DropdownMenu.CheckboxItem
        className="menu-item menu-item-check"
        checked={agent}
        onCheckedChange={(checked) => ws.setMode(checked ? "agent" : "studio")}
      >
        <span className="menu-check" aria-hidden="true">
          {agent && <Icon name="check" size={15} />}
        </span>
        Agent Only
      </DropdownMenu.CheckboxItem>
      {ws.maximized && (
        <MenuItem icon="maximize" onSelect={() => ws.toggleMaximized(ws.maximized!)}>
          Restore {PANEL_LABELS[ws.maximized]}
        </MenuItem>
      )}
      <MenuItem icon="reset" onSelect={ws.resetLayout}>
        Reset layout
      </MenuItem>
    </Menu>
  );
}
