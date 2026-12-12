// The Chalkwise mark (a C flowing into a W), drawn by hand as one path; it takes the text colour, so it
// follows the light and dark themes. viewBox = the mark's own box.
import './logo.css';

export const LOGO_PATH =
  'M 425 316 L 587 316 Q 593 316 589 322 L 572 351 C 563 365 550 373 535 373 L 425 373 C 363 373 315 419 315 476 C 315 509 329 534 352 550 C 360 556 369 555 375 545 L 434 447 C 443 431 455 426 471 426 C 487 425 501 432 509 446 L 562 531 Q 566 537 571 530 L 628 435 C 636 421 650 413 663 413 L 706 413 Q 712 413 709 419 L 597 610 C 583 630 553 629 539 610 L 475 508 Q 471 502 467 509 L 405 612 C 398 625 388 626 374 623 C 307 612 257 552 257 478 C 257 389 332 316 425 316 Z';

export function Logo({ size = 28, title = '巧课利 Chalkwise' }: { size?: number; title?: string }) {
  return (
    <svg className="logo" viewBox="256 315 455 311" height={size} width={(size * 455) / 311} role="img" aria-label={title}>
      <path fill="currentColor" d={LOGO_PATH} />
    </svg>
  );
}
