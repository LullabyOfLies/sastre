// Public settings. Nothing here is secret: the key below is Supabase's publishable key,
// and every table and file is protected by database access rules, not by hiding this key.
export const SUPABASE_URL = 'https://obktgtvusljqkgzxohaz.supabase.co';
export const SUPABASE_KEY = 'sb_publishable_EGgbugultATHyRqcVuoMzQ_B8AGkQqd';
export const MAX_CV_BYTES = 5 * 1024 * 1024;
export const CV_TYPES = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
};
