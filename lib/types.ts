export interface ProjectSummary {
  id: number;
  title: string;
  subject: string;
  generation_mode: "auto" | "solve" | "rewrite" | "improve";
  status: string;
  job_status: string;
  created_at: string;
  updated_at: string;
  section_count: number;
  export_count: number;
  file_count: number;
}

export interface UploadedFileItem {
  id: number;
  project_id: number;
  original_filename: string;
  file_type: "pdf" | "docx" | "image";
  file_size: number;
  extraction_status: "pending" | "ok" | "partial" | "empty" | "failed";
  extraction_note: string;
  page_count: number;
  created_at: string;
}

export interface BriefQuestion {
  number: string;
  text: string;
  marks?: string;
  target_words?: number | null;
  deliverable?: string;
  hint?: string;
}

export interface AssignmentBrief {
  id?: number;
  project_id?: number;
  title: string;
  subject: string;
  ai_summary?: string;
  deliverable_type?:
    | "sql_database"
    | "programming_code"
    | "math_algorithm"
    | "case_study_analysis"
    | "essay_theory"
    | "short_answer_practical"
    | "mixed"
    | string;
  shared_context?: string;
  mode_reason?: string;
  analysis_source?: "ai" | "heuristic";
  analysis_model?: string;
  analysis_note?: string;
  institution?: string;
  department?: string;
  course_code?: string;
  section?: string;
  semester?: string;
  instructor?: string;
  submission_date?: string;
  instructions: string[];
  task_verbs: string[];
  questions: BriefQuestion[];
  word_limit: number | null;
  page_limit: number | null;
  citation_style: string;
  format_requirements: string[];
  practical_requirements: string[];
  submission_instructions: string;
  missing_info: string[];
  recommended_mode: "solve" | "rewrite" | "improve";
  humanize: boolean;
  confirmed_by_user: boolean;
}

export interface SectionAiFeedback {
  score?: number;
  verdict?: "excellent" | "good" | "needs_improvement" | string;
  matches_deliverable_type?: boolean;
  strengths?: string[];
  issues?: string[];
  fix_instructions?: string;
  iterations?: number;
  deliverable_type?: string;
}

export interface AssignmentSection {
  id: number;
  project_id: number;
  ord: number;
  question_number: string;
  heading: string;
  source_text: string;
  generated_text: string;
  edited_text: string;
  status: "pending" | "generating" | "done" | "edited" | "error";
  warnings: string[];
  error: string;
  ai_score?: number | null;
  ai_feedback?: SectionAiFeedback;
  word_count: number;
  updated_at: string;
}

export interface DocumentExportItem {
  id: number;
  project_id: number;
  format: "docx" | "pdf";
  template_used: string;
  renderer: string;
  file_size: number;
  created_at: string;
}

export interface QualityCheckItem {
  id: string;
  label: string;
  status: "pass" | "warn" | "fail";
  detail: string;
}

export interface QualityReport {
  checked_at?: string;
  total_words?: number;
  word_limit?: number | null;
  answered_count?: number;
  total_sections?: number;
  unanswered?: string[];
  average_ai_score?: number | null;
  deliverable_type?: string;
  ready_for_export?: boolean;
  checks?: QualityCheckItem[];
  section_warnings?: Array<{
    section_id: number;
    question_number: string;
    heading: string;
    warnings: string[];
  }>;
}

export interface DocSettings {
  institution?: string;
  department?: string;
  student_name?: string;
  student_id?: string;
  section?: string;
  semester?: string;
  course_code?: string;
  course?: string;
  instructor?: string;
  title?: string;
  date?: string;
  logo_filename?: string;
  font?: string;
  font_size?: number;
  heading_style?: "hec" | "classic" | "modern" | "numbered";
  alignment?: "justify" | "left";
  text_color?: "black" | "navy";
  line_spacing?: number;
  margin_cm?: number;
  center_tables?: boolean;
  center_images?: boolean;
  page_numbers?: boolean;
  cover_page?: boolean;
  toc?: boolean;
  template?: "hec_standard" | "clean_academic" | "simple_university" | "custom";
  citation_style?: string;
  custom_instructions?: string;
  references?: string;
}

export interface AssignmentProject {
  id: number;
  title: string;
  subject: string;
  generation_mode: "auto" | "solve" | "rewrite" | "improve";
  status: string;
  extracted_text: string;
  doc_settings: DocSettings;
  quality_report: QualityReport;
  job_status: "idle" | "running" | "done" | "error";
  job_stage: string;
  job_error: string;
  created_at: string;
  updated_at: string;
  brief: AssignmentBrief | null;
  brief_confirmed: boolean;
  files: UploadedFileItem[];
  sections: AssignmentSection[];
  exports: DocumentExportItem[];
}

export interface StudentProfile {
  id: number;
  label: string;
  student_name: string;
  student_id: string;
  institution: string;
  department: string;
  section: string;
  semester: string;
  logo_filename: string;
  is_default: boolean;
}

export interface SavedCourse {
  id: number;
  course_code: string;
  course_name: string;
  instructor: string;
  citation_style: string;
}

export interface UserSettings {
  ai_provider: "mock" | "openai" | "gemini" | "local";
  ai_model: string;
  local_endpoint: string;
  has_api_key: boolean;
  default_template: "hec_standard" | "clean_academic" | "simple_university" | "custom";
  default_humanize: boolean;
  default_student_details: {
    institution: string;
    department: string;
    student_name: string;
    student_id: string;
    section: string;
    semester: string;
    course_code: string;
    course: string;
    instructor: string;
    logo_filename: string;
  };
  formatting_preferences: {
    font: string;
    font_size: number;
    heading_style: "hec" | "classic" | "modern" | "numbered";
    alignment: "justify" | "left";
    text_color: "black" | "navy";
    line_spacing: number;
    margin_cm: number;
    center_tables: boolean;
    center_images: boolean;
    page_numbers: boolean;
    cover_page: boolean;
    toc: boolean;
    citation_style: string;
    custom_instructions: string;
  };
}
