import { reactive } from "vue";
import { apiRequest } from "../api/client";

const sharedPreviewUrlCache = new Map<number, string>();

export function useAssetHoverPreview(preferSide: "left" | "right" = "left") {
  const hover = reactive({
    visible: false,
    asset: null as any | null,
    url: "",
    top: 120,
    left: 120,
  });

  let hideTimer: ReturnType<typeof setTimeout> | null = null;

  function cancelHide() {
    if (hideTimer) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
  }

  function scheduleHide() {
    cancelHide();
    hideTimer = setTimeout(() => {
      hover.visible = false;
    }, 180);
  }

  function onDropdownToggle(open: boolean) {
    if (!open) {
      cancelHide();
      hover.visible = false;
    }
  }

  async function onHoverAsset(asset: any, evt: MouseEvent) {
    cancelHide();
    const rect = (evt.currentTarget as HTMLElement | null)?.getBoundingClientRect();
    const cardW = 260;
    const cardH = 290;
    let left = 120;
    if (rect) {
      if (preferSide === "left") {
        left = rect.left - cardW - 14;
        if (left < 16) left = rect.right + 14;
      } else {
        left = rect.right + 14;
        if (left + cardW > window.innerWidth - 16) {
          left = Math.max(16, rect.left - cardW - 14);
        }
      }
    }
    const top = rect
      ? Math.max(16, Math.min(window.innerHeight - cardH - 16, rect.top - 40))
      : 120;

    hover.asset = asset;
    hover.left = left;
    hover.top = top;
    hover.visible = true;

    if (sharedPreviewUrlCache.has(asset.id)) {
      hover.url = sharedPreviewUrlCache.get(asset.id) || "";
      return;
    }
    hover.url = "";
    try {
      const res = await apiRequest<{ preview_url: string }>(`/assets/${asset.id}/preview-url`);
      sharedPreviewUrlCache.set(asset.id, res.preview_url);
      if (hover.asset?.id === asset.id) {
        hover.url = res.preview_url;
      }
    } catch {
      // ignore non-video placeholder errors
    }
  }

  return {
    hover,
    cancelHide,
    scheduleHide,
    onDropdownToggle,
    onHoverAsset,
  };
}
