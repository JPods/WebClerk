/** One model's JSON definition from the server, or why it did not come. Neither, while it is being read. */
import { useEffect, useState } from 'react';
import { getModelJson, refusedFrom, type ModelJson } from '@/api/wcapi';

export function useModelJson(model: string): { found?: ModelJson; error?: string } {
  const [answer, setAnswer] = useState<{ of: string; found?: ModelJson; error?: string }>({ of: '' });
  useEffect(() => {
    let current = true;
    getModelJson(model).then(
      (found) => { if (current) setAnswer({ of: model, found }); },
      (e) => { if (current) setAnswer({ of: model, error: refusedFrom(e).message }); });
    return () => { current = false; };
  }, [model]);
  return answer.of === model ? answer : {};
}
