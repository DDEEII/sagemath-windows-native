;; Load the same components as Maxima 5.49.0's mk:defsystem form, in order.
;; A relocatable Windows runtime has no C compiler in the user's PATH.
;; Load Lisp source directly instead of invoking ECL's native compiler.
(let ((directory (maxima::maxima-load-pathname-directory)))
  (dolist (name '("mring" "lu" "linalgcholesky" "eigens-by-jacobi"
                  "linalg-extra" "matrixexp" "linalg-utilities"))
    (load (merge-pathnames (make-pathname :name name :type "lisp") directory))))
