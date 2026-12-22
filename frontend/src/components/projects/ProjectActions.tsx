import { ContextMenu } from "radix-ui";
import { Fragment, type ReactNode } from "react";

import type { Project } from "../../api/types";
import { IconButton } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { Menu, MenuItem, MenuSeparator } from "../ui/Menu";
import { toggleFavorite } from "./favorites";
import type { ProjectAction, ProjectActionsApi } from "./useProjectActions";

/**
 * Favorite toggle plus the "more" menu for one project. Render `actions.extras` once,
 * outside any context-menu trigger, so dialog events do not bubble into the card.
 */
export function ProjectActions({
  project,
  favorite,
  actions,
}: {
  project: Project;
  favorite: boolean;
  actions: ProjectActionsApi;
}) {
  return (
    <div className="project-actions">
      <IconButton
        icon="star"
        size="sm"
        label={
          favorite ? `Remove ${project.name} from favorites` : `Add ${project.name} to favorites`
        }
        aria-pressed={favorite}
        className="favorite-button"
        onClick={() => toggleFavorite(project.id)}
      />
      <Menu
        trigger={<IconButton icon="menu" size="sm" label={`More actions for ${project.name}`} />}
      >
        {actions.items.map((item) => (
          <MenuItemWithSeparator key={item.key} item={item} />
        ))}
      </Menu>
    </div>
  );
}

function MenuItemWithSeparator({ item }: { item: ProjectAction }) {
  return (
    <>
      {item.separatorBefore && <MenuSeparator />}
      <MenuItem icon={item.icon} danger={item.danger} onSelect={item.onSelect}>
        {item.label}
      </MenuItem>
    </>
  );
}

/** Right-click (or the context-menu key) on a project card opens the same actions. */
export function ProjectContextMenu({
  actions,
  children,
}: {
  actions: ProjectActionsApi;
  children: ReactNode;
}) {
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild>{children}</ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content className="menu">
          {actions.items.map((item) => (
            <Fragment key={item.key}>
              {item.separatorBefore && <ContextMenu.Separator className="menu-separator" />}
              <ContextMenu.Item
                className={item.danger ? "menu-item menu-item-danger" : "menu-item"}
                onSelect={item.onSelect}
              >
                <Icon name={item.icon} size={16} />
                {item.label}
              </ContextMenu.Item>
            </Fragment>
          ))}
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  );
}
