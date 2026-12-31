#!/usr/bin/env bash
# Parse one line from `rpm -q{p,} --requires/--provides` as RPM-MD.
# Rich dependencies are an expression in a single RPM dependency string, not
# multiple independent dependencies. Keep the complete expression in `name`.
entry_from_dep() {
  local line="$1" name flags="" rest evr epoch ver rel

  # RPM prints rich dependency expressions as one parenthesized string, e.g.
  # `(foo or bar)` or `(foo >= 2 and (bar if baz))`. Splitting at whitespace
  # silently changed their meaning and made the repo solver see only `'(foo'`.
  if [[ "$line" == \(*\) ]]; then
    printf '      <rpm:entry name="%s"/>\n' "$(xml_esc "$line")"
    return
  fi

  name="${line%% *}"
  rest="${line#* }"
  if [[ "$rest" == "<= "* ]]; then flags="LE"; evr="${rest#<= }"; fi
  if [[ "$rest" == ">= "* ]]; then flags="GE"; evr="${rest#>= }"; fi
  if [[ "$rest" == "> "* ]]; then flags="GT"; evr="${rest#> }"; fi
  if [[ "$rest" == "< "* ]]; then flags="LT"; evr="${rest#< }"; fi
  if [[ "$rest" == "= "* ]]; then flags="EQ"; evr="${rest#= }"; fi
  if [ -z "$flags" ]; then
    printf '      <rpm:entry name="%s"/>\n' "$(xml_esc "$name")"
    return
  fi

  evr="${evr#"${evr%%[![:space:]]*}"}"
  evr="${evr%"${evr##*[![:space:]]}"}"
  IFS='|' read -r epoch ver rel <<<"$(parse_evr "$evr")"
  if [ -z "$ver" ]; then
    printf '      <rpm:entry name="%s"/>\n' "$(xml_esc "$name")"
    return
  fi
  if [ -n "$rel" ]; then
    printf '      <rpm:entry name="%s" flags="%s" epoch="%s" ver="%s" rel="%s"/>\n' \
      "$(xml_esc "$name")" "$flags" "$epoch" "$(xml_esc "$ver")" "$(xml_esc "$rel")"
  else
    printf '      <rpm:entry name="%s" flags="%s" epoch="%s" ver="%s"/>\n' \
      "$(xml_esc "$name")" "$flags" "$epoch" "$(xml_esc "$ver")"
  fi
}
