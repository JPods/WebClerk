/** The training quizzes this installation holds: Settings named alice-employee-qa-{topic} with config.questions. */
import { getRecords } from '@/api/wcapi';

export interface QuizAnswer {
  ida: string;       // "{setting_id}-{q_seq}-{a_seq}"
  answer: string;
}

export interface QuizQuestion {
  ida: string;       // "{setting_id}-{seq}" — stable
  uuid?: string;
  seq?: number;
  question: string;
  answers: QuizAnswer[];
  correct?: string;  // ida of correct answer
  explanation?: string;
}

export interface QuizSet {
  setting_id: number;
  topic: string;
  questions: QuizQuestion[];
}

/** Those that have a question. */
export async function readQuizSets(): Promise<QuizSet[]> {
  const res = await getRecords('setting', { name__startswith: 'alice-employee-qa-', limit: 100 });
  return (res?.results || [])
    .filter((s: any) => !s.name.includes('-response-') && s.config?.questions?.length > 0)
    .map((s: any) => ({
      setting_id: s.id,
      topic: s.name.replace('alice-employee-qa-', '').replace(/-/g, ' '),
      questions: [...s.config.questions].sort((a: any, b: any) => (a.seq || 0) - (b.seq || 0)),
    }));
}
