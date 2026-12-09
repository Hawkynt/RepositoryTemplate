package Fixture::Polyglot;
use strict;
use warnings;

our $VERSION = '1.2.3';

sub add { return $_[0] + $_[1] }

sub mark_ran {
    my ($name) = @_;
    open my $fh, '>', "$ENV{TEST_RESULTS_DIR}/$name" or die "marker $name: $!";
    print {$fh} "ran\n";
    close $fh;
}

1;
