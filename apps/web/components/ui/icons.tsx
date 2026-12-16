/**
 * The interface's line icons, all in one place so they stay consistent
 * (docs/ui-redesign-v3.md section 1): Lucide outline icons, 20 px by default
 * with a 1.75 stroke, in the current text colour.
 *
 * Use them as components: `<Icon.Upload />`, `<Icon.Check size={14} />`. A
 * size passed in wins, so a small glyph inside a chip stays small.
 */
import {
  Archive,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  BadgeCheck,
  Binoculars,
  BookOpen,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Circle,
  CircleCheck,
  CircleDashed,
  ClipboardCheck,
  Clock,
  Copy,
  Crosshair,
  Download,
  Ellipsis,
  ExternalLink,
  FileDiff,
  Files,
  FileText,
  Folder,
  Hand,
  House,
  Info,
  Layers,
  LayoutDashboard,
  Lightbulb,
  Link,
  LogOut,
  Magnet,
  Mail,
  MapPin,
  MessageCircle,
  MessageSquare,
  Minus,
  Moon,
  MousePointer2,
  PanelLeft,
  PanelRight,
  PenLine,
  PencilRuler,
  Plus,
  Quote,
  RotateCw,
  Ruler,
  Search,
  Sparkles,
  Square,
  SquareDashed,
  Sun,
  Table,
  Tag,
  ThumbsDown,
  ThumbsUp,
  TriangleExclamationPoint,
  Upload,
  User,
  Users,
  Wrench,
  X,
  Zap,
  // Company knowledge (docs/company-knowledge.md)
  CircleX,
  CloudUpload,
  DraftingCompass,
  FileSpreadsheet,
  FolderClock,
  GitMerge,
  LibraryBig,
  List,
  LocateFixed,
  Maximize2,
  Trash2,
  Waypoints,
  ZoomIn,
  ZoomOut,
  type LucideIcon,
} from "lucide-react";
import type { SVGProps } from "react";

export interface IconProps extends Omit<SVGProps<SVGSVGElement>, "children" | "ref"> {
  /** Width and height in CSS pixels, e.g. 20 (the default) or 14 inside a chip. */
  size?: number;
}

function make(Glyph: LucideIcon, name: string, extra?: Partial<IconProps>) {
  function IconComponent({ size = 20, strokeWidth = 1.75, ...rest }: IconProps) {
    return <Glyph size={size} strokeWidth={strokeWidth} aria-hidden="true" focusable="false" {...extra} {...rest} />;
  }
  IconComponent.displayName = `Icon.${name}`;
  return IconComponent;
}

export const Icon = {
  // Navigation and disclosure
  ChevronDown: make(ChevronDown, "ChevronDown"),
  ChevronUp: make(ChevronUp, "ChevronUp"),
  ChevronRight: make(ChevronRight, "ChevronRight"),
  ChevronLeft: make(ChevronLeft, "ChevronLeft"),
  ArrowRight: make(ArrowRight, "ArrowRight"),
  ArrowLeft: make(ArrowLeft, "ArrowLeft"),
  ArrowUp: make(ArrowUp, "ArrowUp"),
  External: make(ExternalLink, "External"),
  Close: make(X, "Close"),
  More: make(Ellipsis, "More"),

  // Actions
  Check: make(Check, "Check"),
  Minus: make(Minus, "Minus"),
  Plus: make(Plus, "Plus"),
  Upload: make(Upload, "Upload"),
  Download: make(Download, "Download"),
  Stop: make(Square, "Stop", { fill: "currentColor", strokeWidth: 0 }),
  Retry: make(RotateCw, "Retry"),
  Copy: make(Copy, "Copy"),
  Mail: make(Mail, "Mail"),
  Target: make(Crosshair, "Target"),
  ThumbUp: make(ThumbsUp, "ThumbUp"),
  ThumbDown: make(ThumbsDown, "ThumbDown"),
  Comment: make(MessageSquare, "Comment"),
  User: make(User, "User"),
  Users: make(Users, "Users"),
  Pencil: make(PenLine, "Pencil"),
  Triage: make(CircleDashed, "Triage"),
  Archive: make(Archive, "Archive"),
  LogOut: make(LogOut, "LogOut"),

  // The AI mark: what an agent did or can do.
  Spark: make(Sparkles, "Spark"),

  // Views and panels (the workspace's icon rail uses these five)
  Review: make(Zap, "Review"),
  Issues: make(MessageCircle, "Issues"),
  Checklist: make(ClipboardCheck, "Checklist"),
  Guidelines: make(BookOpen, "Guidelines"),
  Changes: make(FileDiff, "Changes"),
  Inspectors: make(Binoculars, "Inspectors"),
  Sheets: make(Files, "Sheets"),
  Layers: make(Layers, "Layers"),
  PanelLeft: make(PanelLeft, "PanelLeft"),
  PanelRight: make(PanelRight, "PanelRight"),
  Canvas: make(PencilRuler, "Canvas"),
  File: make(FileText, "File"),
  Home: make(House, "Home"),
  Folder: make(Folder, "Folder"),

  // Canvas tools
  Move: make(Hand, "Move"),
  Select: make(MousePointer2, "Select"),
  Measure: make(Ruler, "Measure"),
  Area: make(SquareDashed, "Area"),
  Pin: make(MapPin, "Pin"),
  Snap: make(Magnet, "Snap"),

  // Status
  Info: make(Info, "Info"),
  Warning: make(TriangleExclamationPoint, "Warning"),
  Circle: make(Circle, "Circle"),
  CheckCircle: make(CircleCheck, "CheckCircle"),
  Sun: make(Sun, "Sun"),
  Moon: make(Moon, "Moon"),
  Quote: make(Quote, "Quote"),
  Clock: make(Clock, "Clock"),

  // Dashboard and knowledge
  Search: make(Search, "Search"),
  Dashboard: make(LayoutDashboard, "Dashboard"),
  Knowledge: make(BookOpen, "Knowledge"),
  Lesson: make(Lightbulb, "Lesson"),
  Link: make(Link, "Link"),
  Table: make(Table, "Table"),
  Tag: make(Tag, "Tag"),
  Rule: make(BadgeCheck, "Rule"),
  Tool: make(Wrench, "Tool"),

  // Company knowledge: the library, the graph and its review
  Library: make(LibraryBig, "Library"),
  Graph: make(Waypoints, "Graph"),
  CloudUpload: make(CloudUpload, "CloudUpload"),
  Spec: make(FileText, "Spec"),
  Details: make(DraftingCompass, "Details"),
  Spreadsheet: make(FileSpreadsheet, "Spreadsheet"),
  PastProject: make(FolderClock, "PastProject"),
  Delete: make(Trash2, "Delete"),
  Merge: make(GitMerge, "Merge"),
  Focus: make(LocateFixed, "Focus"),
  ZoomIn: make(ZoomIn, "ZoomIn"),
  ZoomOut: make(ZoomOut, "ZoomOut"),
  Fit: make(Maximize2, "Fit"),
  List: make(List, "List"),
  Reject: make(CircleX, "Reject"),
};
