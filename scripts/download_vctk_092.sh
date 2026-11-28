#!/bin/zsh

set -u

project_root=${0:A:h:h}
vctk_dir="$project_root/local-data/authorized-voices/vctk"
archive_file="$vctk_dir/VCTK-Corpus-0.92.zip"
assembly_file="$vctk_dir/VCTK-Corpus-0.92.zip.assembling"
parts_dir="$vctk_dir/.parts"
source_url='https://datashare.ed.ac.uk/server/api/core/bitstreams/535f4286-e54c-4038-838c-a02285e32cb2/content'
total_size=11747302977
expected_md5='8a6ba2946b36fcbef0212cad601f4bfa'
connections=16

mkdir -p "$vctk_dir"
if [[ -f "$archive_file" ]]; then
  archive_size=$(stat -f %z "$archive_file")
  archive_md5=$(md5 -q "$archive_file")
  if (( archive_size == total_size )) && [[ "$archive_md5" == "$expected_md5" ]]; then
    print "verified_archive=$archive_file"
    print "bytes=$archive_size"
    print "md5=$archive_md5"
    exit 0
  fi
  print -u2 "Existing archive failed validation; move it aside before retrying."
  exit 2
fi

mkdir -p "$parts_dir"
chunk=$(((total_size + connections - 1) / connections))

download_range() {
  local label=$1
  local range_start=$2
  local range_end=$3
  local part_file=$4
  local expected_size
  local current_size
  local next_byte

  expected_size=$((range_end - range_start + 1))
  [[ -f "$part_file" ]] || : > "$part_file"

  while true; do
    current_size=$(stat -f %z "$part_file")
    if (( current_size == expected_size )); then
      printf '%s complete bytes=%d\n' "$label" "$current_size"
      return 0
    fi
    if (( current_size > expected_size )); then
      printf '%s oversized actual=%d expected=%d\n' \
        "$label" "$current_size" "$expected_size" >&2
      return 1
    fi

    next_byte=$((range_start + current_size))
    printf '%s resume=%d end=%d remaining=%d\n' \
      "$label" "$next_byte" "$range_end" "$((expected_size - current_size))"
    curl --silent --show-error --fail \
      --connect-timeout 30 --max-time 300 \
      --range "$next_byte-$range_end" "$source_url" >> "$part_file"
    if (( $? != 0 )); then
      sleep 3
    fi
  done
}

typeset -a pids
for index in {0..15}; do
  range_start=$((index * chunk))
  range_end=$((range_start + chunk - 1))
  if (( range_end >= total_size )); then
    range_end=$((total_size - 1))
  fi
  label=$(printf 'part-%02d' "$index")
  download_range "$label" "$range_start" "$range_end" "$parts_dir/$label" &
  pids+=($!)
done

exit_code=0
for pid in $pids; do
  if ! wait "$pid"; then
    exit_code=1
  fi
done
if (( exit_code != 0 )); then
  print -u2 'At least one range failed validation.'
  exit "$exit_code"
fi

: > "$assembly_file"
for index in {0..15}; do
  part_file=$(printf '%s/part-%02d' "$parts_dir" "$index")
  cat "$part_file" >> "$assembly_file"
done

actual_size=$(stat -f %z "$assembly_file")
if (( actual_size != total_size )); then
  print -u2 "Assembled size mismatch: actual=$actual_size expected=$total_size"
  exit 1
fi

actual_md5=$(md5 -q "$assembly_file")
if [[ "$actual_md5" != "$expected_md5" ]]; then
  print -u2 "MD5 mismatch: actual=$actual_md5 expected=$expected_md5"
  exit 1
fi

mv "$assembly_file" "$archive_file"
print "verified_archive=$archive_file"
print "bytes=$actual_size"
print "md5=$actual_md5"
