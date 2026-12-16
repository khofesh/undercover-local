import { useCallback, useEffect, useState } from "react";

export interface Loaded<T> {
  data: T | undefined;
  error: string | undefined;
  reload: () => void;
}

export function useData<T>(
  load: () => Promise<T>,
  everyMs: number | null = null,
): Loaded<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    const fetchOnce = () => {
      load()
        .then((value) => {
          if (live) {
            setData(value);
            setError(undefined);
          }
        })
        .catch((reason: unknown) => {
          if (live) setError(String(reason));
        });
    };
    fetchOnce();
    const timer =
      everyMs === null ? undefined : setInterval(fetchOnce, everyMs);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [load, everyMs, version]);

  const reload = useCallback(() => {
    setVersion((v) => v + 1);
  }, []);
  return { data, error, reload };
}

export function useRoute(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onChange = () => {
      setHash(window.location.hash);
    };
    window.addEventListener("hashchange", onChange);
    return () => {
      window.removeEventListener("hashchange", onChange);
    };
  }, []);
  return hash;
}
