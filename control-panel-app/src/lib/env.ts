const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]'])

function isLocalHost(hostname: string): boolean {
  return LOCAL_HOSTS.has(hostname) || hostname.endsWith('.localhost')
}

/**
 * Признак локального/дев-стенда: активный dev-сервер Vite или локальный хост
 * (например, собранный фронт, раздаваемый локальным FastAPI / `vite preview`).
 */
export const IS_DEV_ENV: boolean =
  import.meta.env.DEV || (typeof window !== 'undefined' && isLocalHost(window.location.hostname))

/** Подменяет favicon на красный вариант в DEV-окружении, чтобы вкладку было сразу видно. */
export function applyDevFavicon(): void {
  if (!IS_DEV_ENV || typeof document === 'undefined') return

  for (const el of document.querySelectorAll('link[rel~="icon"]')) {
    el.remove()
  }

  const link = document.createElement('link')
  link.rel = 'icon'
  link.type = 'image/svg+xml'
  link.href = `${import.meta.env.BASE_URL}favicon-dev.svg`
  document.head.appendChild(link)
}
